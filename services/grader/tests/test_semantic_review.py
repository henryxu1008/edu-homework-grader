"""Offline E4 verification tests. All evidence and model replies are synthetic."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from edu_grader import main
from edu_grader.contextual_reading import Observation, ReadingContext, TextRange, joint_review
from edu_grader.reading_assistance import AssistanceRequest
from edu_grader.semantic_review import (
    Findings,
    LocalReviewer,
    assisted_review,
    content_for,
    reconcile,
    response_schema,
)
from test_reading_nli import PAIR, SIMILAR, SINGLE, rubric


class Certain:
    def scores(self, premise, hypotheses):
        return [1.0] * len(hypotheses)


class Parser:
    """Real offsets without a sentence model. Each fixture has one anchor per sentence."""

    def extract(self, request):
        observations = []
        material = request.reading_material
        for point in request.rule.scoring_points:
            phrase = point.evidence_phrases[0]
            start = material.lower().index(phrase.lower())
            end = start + len(phrase)
            observations.append(
                Observation(
                    ReadingContext(
                        focus="detail",
                        source=TextRange(
                            start=material.rfind(".", 0, start) + 1,
                            end=material.index(".", end) + 1,
                        ),
                        anchor=TextRange(start=start, end=end),
                    )
                )
            )
        return observations


def snapshot(
    answer="The bell rope had snapped.",
    material="The bell rope had snapped. The show ended early.",
    rule=SINGLE,
    prompt="Why did the show end early?",
):
    request = AssistanceRequest(
        schema_version="reading-evidence-v2",
        prompt=prompt,
        reading_material=material,
        text=answer,
        rule=rule,
    )
    return request, joint_review(request, SIMILAR, Certain(), Parser())


def finding(point=1, source_ids=None, **overrides):
    checks = dict.fromkeys(["actor", "action", "object", "relation", "quantity"], "aligned")
    return {
        "point": point,
        "source_ids": [point] if source_ids is None else source_ids,
        "checks": checks | overrides,
    }


def facts(*items):
    return Findings.model_validate({"points": list(items)})


def test_unflagged_literal_answer_still_gets_semantic_review():
    request, old = snapshot()
    assert not old.points[0].risks
    revised = reconcile(request, old, facts(finding(relation="conflict")))
    point = revised.points[0]
    assert point.semantic.status == "contradicted"
    assert point.semantic.previous_risks == []
    assert point.reason == "needs_check" and "context" in point.risks
    assert revised.requires_review and not old.points[0].risks


@pytest.mark.parametrize(
    ("phrase", "answer", "risk"),
    [
        ("walked three miles", "Walked five miles.", "quantity"),
        ("walked three miles", "Walked three metres.", "quantity"),
        ("walked 3 miles in 2 hours", "Walked 5 miles in 2 hours.", "quantity"),
        ("walked 3 miles in 2 hours", "Walked 2 miles in 3 hours.", "quantity"),
        ("the bell rope had snapped", "The bell rope had not snapped.", "negation"),
        ("the bell rope had snapped", "The bell rope didn't snap.", "negation"),
        ("the door was not open", "The door was open.", "negation"),
        ("the bell rope had snapped", "It was untrue that the bell rope had snapped.", "negation"),
        ("the fox chased the hare", "The hare chased the fox.", "relation"),
        ("the box was green", "The box was red.", "entity"),
        ("the bell rope had snapped", "Had the bell rope snapped?", "uncertain"),
    ],
)
def test_explicit_conflicts_survive_even_a_unanimous_model(phrase, answer, risk):
    request, old = snapshot(answer, phrase + ".", rubric(("", phrase, "another wording")))
    assert risk in old.points[0].risks
    point = reconcile(request, old, facts(finding())).points[0]
    assert risk in point.semantic.previous_risks
    assert risk in point.risks and point.reason == "needs_check"


@pytest.mark.parametrize(
    ("answer", "needs_review"),
    [
        ("Walked 3 miles before lunch and 5 miles after lunch.", False),
        ("Walked 5 miles before lunch and 3 miles after lunch.", True),
        ("Walked 3 miles after lunch and 5 miles before lunch.", True),
    ],
)
def test_repeated_measurements_need_unchanged_bindings(answer, needs_review):
    phrase = "walked 3 miles before lunch and 5 miles after lunch"
    request, old = snapshot(
        answer,
        "Ray " + phrase + ".",
        rubric(("", phrase, "another wording")),
        "How far did Ray walk before and after lunch?",
    )
    point = reconcile(request, old, facts(finding())).points[0]
    assert bool(point.risks) is needs_review
    assert point.reason == ("needs_check" if needs_review else "semantic_support")


def test_aligned_actor_cannot_clear_an_unchecked_object_conflict():
    rule = rubric(("", "put a ticket in the jar", "placed a ticket in the jar"))
    request, old = snapshot(
        "Put a ticket in the box.",
        "Al put a ticket in the jar.",
        rule,
        "What did Al do?",
    )
    assert "entity" in old.points[0].risks
    reviewed = reconcile(request, old, facts(finding(actor="aligned", object="irrelevant")))
    assert "entity" in reviewed.points[0].risks


def test_equivalent_inverse_paraphrase_clears_a_soft_risk_only_with_relevant_support():
    phrase = "a minute before the film began"
    rule = rubric(("", phrase, "one minute before the film started"))
    request, old = snapshot(
        "The film began a minute after the lights went out.",
        "The lights went out a minute before the film began.",
        rule,
        "When did the lights go out?",
    )
    assert "relation" in old.points[0].risks
    unsupported = reconcile(request, old, facts(finding(relation="irrelevant"))).points[0]
    assert "relation" in unsupported.risks
    supported = reconcile(request, old, facts(finding())).points[0]
    assert supported.semantic.previous_risks == old.points[0].risks
    assert supported.reason == "semantic_support" and not supported.risks


@pytest.mark.parametrize("decision", ["unknown", "irrelevant", "conflict"])
def test_inconclusive_or_contradictory_checks_never_remove_old_warnings(decision):
    request, old = snapshot("Did the bell rope snap?")
    assert "uncertain" in old.points[0].risks
    entry = finding()
    entry["checks"] = dict.fromkeys(entry["checks"], decision)
    result = reconcile(request, old, facts(entry)).points[0]
    flag = "context" if decision == "conflict" else "insufficient"
    assert flag in result.risks and set(old.points[0].risks) <= set(result.risks)
    assert result.reason == "needs_check"


def test_evidence_is_reconstructed_from_unicode_offsets_and_only_known_fields_are_sent():
    material = "  🔔 The bell rope had snapped.\r\n  That ended the show.  Another fact."
    request, old = snapshot("The rope broke.", material)
    body = json.loads(content_for(request, old))
    assert set(body) == {"passage", "question", "answer", "points"}
    assert body["points"] == [
        {
            "point": 1,
            "subject": "",
            "reference": "the bell rope had snapped",
            "anchor_line": 1,
            "citation_options": ["1+2", "1+2+3", "1+3"],
        }
    ]
    assert body["answer"] == request.text and body["question"] == request.prompt
    reviewed = reconcile(request, old, facts(finding(source_ids=[2, 1])))
    sem = reviewed.points[0].semantic
    assert [material[s.start : s.end] for s in sem.source_quotes] == [
        "🔔 The bell rope had snapped.",
        "That ended the show.",
    ]
    assert request.text[sem.answer_quote.start : sem.answer_quote.end] == request.text


@pytest.mark.parametrize("ids", [[], [0], [-1], [1, 3], [1, 1], [2], [1, 2, 3, 4]])
def test_source_ids_must_cover_original_anchor_and_be_distinct_and_in_bounds(ids):
    request, old = snapshot()
    with pytest.raises(ValueError):
        reconcile(request, old, facts(finding(source_ids=ids)))


@pytest.mark.parametrize(
    "patch",
    [
        {"point": True},
        {"point": "1"},
        {"source_ids": [True]},
        {"source_ids": ["1"]},
        {"checks": {"actor": "aligned"}},
        {"source_quotes": ["A fabricated claim."]},
        {"answer_quote": "A fabricated answer."},
        {"score": 1},
        {"confidence": 0.99},
        {"requires_review": False},
    ],
)
def test_provider_cannot_supply_text_marks_or_untyped_evidence(patch):
    with pytest.raises(ValidationError):
        facts(finding() | patch)


def paired(answer="Maya stood beside the gate. Leo stood under the window."):
    return snapshot(
        answer,
        "Maya stood beside the gate. Leo stood under the window.",
        PAIR,
        "Where did Maya and Leo each stand?",
    )


@pytest.mark.parametrize(
    "items",
    [
        [],
        [finding()],
        [finding(), finding()],
        [finding(2), finding()],
        [finding(1, [2]), finding(2, [1])],
        [finding(), finding(2), finding(3)],
    ],
)
def test_dual_point_identity_and_coverage_are_checked_as_one_unit(items):
    request, old = paired()
    with pytest.raises(ValueError):
        reconcile(request, old, facts(*items))


@pytest.mark.parametrize(
    ("answer", "unresolved"),
    [
        ("Maya stood beside the gate.", [1]),
        ("Maya stood under the window. Leo stood beside the gate.", [0, 1]),
    ],
)
def test_model_cannot_fill_missing_or_swapped_subjects_from_the_passage(answer, unresolved):
    request, old = paired(answer)
    reviewed = reconcile(request, old, facts(finding(), finding(2)))
    assert [i for i, p in enumerate(reviewed.points) if "ownership" in p.risks] == unresolved


@pytest.mark.parametrize("case", ["size", "unverified", "wrong_point", "no_anchor"])
def test_ineligible_snapshot_does_not_reach_the_reviewer(case):
    request, old = snapshot()
    if case == "size":
        request.text = "x" * 601
    elif case == "unverified":
        old.points[0].risks = ["source"]
        old.points[0].context.source = None
    elif case == "wrong_point":
        old.points[0].code = "other"
    else:
        old.points[0].context.anchor = None

    class NeverCalled:
        def review(self, content):
            pytest.fail("Unverified input crossed the model boundary")

    assert assisted_review(request, old, NeverCalled()) is old


PATH = "/v1/assist/reading"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("READING_NLI_MODEL_DIRECTORY", raising=False)
    monkeypatch.delenv("READING_REVIEW_LOCAL_PORT", raising=False)
    monkeypatch.setattr(main, "_load_semantic_similarity", lambda _: SIMILAR)
    with TestClient(main.app) as test_client:
        assert main.app.state.reading_reviewer is None
        main.app.state.reading_parser = Parser()
        main.app.state.reading_nli = Certain()
        yield test_client


def completion(*points, finish="stop", refusal=None):
    message = dict(content=json.dumps({"points": list(points)}), refusal=refusal)
    return httpx.Response(200, json={"choices": [dict(message=message, finish_reason=finish)]})


@pytest.fixture
def transport(monkeypatch):
    """Intercept at the HTTP transport boundary, with no listener or model needed."""
    calls = []
    replies = []

    async def handle(_, request):
        calls.append(request)
        if not replies:
            pytest.fail("Unexpected request or redirect")
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return calls, replies


@pytest.mark.parametrize("port", [None, "https://example.invalid", "9347"])
def test_review_port_only_accepts_local_opt_in(monkeypatch, port, transport):
    calls, replies = transport
    monkeypatch.setenv("READING_NLI_MODEL_DIRECTORY", "synthetic")
    if port is None:
        monkeypatch.delenv("READING_REVIEW_LOCAL_PORT", raising=False)
    else:
        monkeypatch.setenv("READING_REVIEW_LOCAL_PORT", port)
    monkeypatch.setattr(main, "_load_semantic_similarity", lambda _: SIMILAR)
    monkeypatch.setattr(main, "LocalClassifier", lambda *_: Certain())
    monkeypatch.setattr(main, "ContextParser", Parser)
    request, old = snapshot()
    with TestClient(main.app) as client:
        if port == "9347":
            replies.append(completion(finding()))
        result = client.post(PATH, json=request.model_dump())
        assert result.status_code == 200
        if port == "9347":
            assert result.json()["schema_version"] == "reading-evidence-v3"
            assert len(calls) == 1
        else:
            assert not calls
            assert result.json() == old.model_dump()
    assert main.app.state.reading_reviewer is None


def test_opt_in_reviews_every_point_without_exposing_grades_or_changing_the_snapshot(
    client, transport
):
    calls, replies = transport
    request, old = paired()
    original = request.model_dump()
    assert client.post(PATH, json=original).json() == old.model_dump()
    assert not calls
    main.app.state.reading_reviewer = LocalReviewer(9347)
    replies.append(completion(finding(), finding(2, actor="conflict")))
    response = client.post(PATH, json=original)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    result = response.json()
    assert set(result) == {"schema_version", "model", "requires_review", "points"}
    assert result["schema_version"] == "reading-evidence-v3" and result["requires_review"] is True
    first, second = result["points"]
    assert first["reason"] == "semantic_support" and first["risks"] == []
    assert second["reason"] == "needs_check" and "context" in second["risks"]
    assert second["semantic"]["checks"]["actor"] == "conflict"
    for point in result["points"]:
        assert set(point) == {"code", "reason", "risks", "context", "semantic"}
        assert set(point["semantic"]) == {
            "status",
            "source_quotes",
            "answer_quote",
            "previous_risks",
            "checks",
        }
    assert request.text not in response.text
    assert "score" not in response.text and "confidence" not in response.text
    assert request.model_dump() == original
    (call,) = calls
    assert str(call.url) == "http://127.0.0.1:9347/v1/chat/completions"
    assert call.method == "POST" and "authorization" not in call.headers
    payload = json.loads(call.content)
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert json.loads(payload["messages"][-1]["content"]) == json.loads(content_for(request, old))


@pytest.mark.parametrize(
    "bad_reply",
    [
        TimeoutError("private diagnostic"),
        httpx.ReadTimeout("private diagnostic"),
        httpx.Response(307, headers={"Location": "https://example.invalid"}),
        httpx.Response(503, text="private diagnostic"),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": None, "finish_reason": "stop"}]}),
        httpx.Response(200, content=b"x" * 33000),
        completion(finding(), finish="length"),
        completion(finding(), refusal="private diagnostic"),
        completion(finding() | {"score": 1}),
        completion(finding(source_ids=[2])),
        completion(finding(), finding()),
    ],
)
def test_endpoint_atomically_falls_back_without_dropping_warnings(client, transport, bad_reply):
    calls, replies = transport
    main.app.state.reading_reviewer = LocalReviewer(9347)
    request, old = snapshot("Did the bell rope snap?")
    assert old.points[0].risks
    replies.append(bad_reply)
    response = client.post(PATH, json=request.model_dump())
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert "private diagnostic" not in response.text
    assert response.json() == old.model_dump()
    assert len(calls) == 1
    assert not main.app.state.reading_lock.locked()


@pytest.mark.parametrize(
    "patch",
    [
        {"text": "student name: Pat"},
        {"prompt": "Contact reader@example.invalid"},
        {"reading_material": "The bell rope had snapped. Phone: 1234567890"},
        {"student_id": "unknown"},
    ],
)
def test_identifying_or_unexpected_fields_never_reach_local_reviewer(client, transport, patch):
    calls, _ = transport
    main.app.state.reading_reviewer = LocalReviewer(9347)
    request, _ = snapshot()
    assert client.post(PATH, json=request.model_dump() | patch).status_code == 422
    assert not calls


@pytest.mark.parametrize("port", [-1, 0, 80, 65536])
def test_local_transport_refuses_invalid_ports(port):
    with pytest.raises(ValueError):
        LocalReviewer(port)


def test_decoding_bounds_follow_each_question_without_mutating_the_shared_schema():
    for pair, count in ((True, 2), (False, 1), (True, 2)):
        req, old = paired() if pair else snapshot()
        schema = response_schema(content_for(req, old))
        points = schema["properties"]["points"]
        assert points["minItems"] == points["maxItems"] == count
        fields = schema["$defs"]["Finding"]["properties"]
        assert fields["point"]["enum"] == list(range(1, count + 1))
        citations = fields["source_ids"]
        assert citations["minItems"] == 1 and citations["maxItems"] == 2
        assert citations["items"]["enum"] == [1, 2]


def reviewed(phrase, answer, **checks):
    request, old = snapshot(
        answer, phrase + ".", rubric(("", phrase, "other wording")), "What happened?"
    )
    return reconcile(request, old, facts(finding(**checks))).points[0]


@pytest.mark.parametrize(
    "phrase, answer, risk",
    [
        ("replaced the starch with flour", "Flour was used instead of starch.", "negation"),
        (
            "the lid kept air from entering the jar",
            "It was sealed so air could not enter the jar.",
            "negation",
        ),
        ("she sang after she arrived", "She sang once she'd arrived.", "quantity"),
    ],
)
def test_scope_changes_still_need_model_evidence(phrase, answer, risk):
    point = reviewed(phrase, answer)
    assert risk in point.semantic.previous_risks
    assert not point.risks
    assert risk in reviewed(phrase, answer, relation="unknown").risks
    assert risk in reviewed(phrase, answer, relation="irrelevant").risks


@pytest.mark.parametrize(
    "phrase, answer, risk",
    [
        ("replaced the starch with flour", "Starch was used instead of flour.", "negation"),
        ("replaced the starch with flour", "Flour was not used instead of starch.", "negation"),
        ("the lid kept air from entering", "The lid did not keep air out.", "negation"),
        ("chose tea", "He chose coffee instead of tea.", "negation"),
        ("picked green apples", "She picked red apples instead of green apples.", "negation"),
        ("prevented her from getting wet", "She hid so she could not stay dry.", "negation"),
        ("prevented the dog from escaping", "It was closed so it could not eat.", "negation"),
        ("she sang twice", "She sang once.", "quantity"),
        ("the flag was above the clock", "The flag was below the clock.", "relation"),
        ("the flag was north of the clock", "The flag was south of the clock.", "relation"),
        ("the bell rang before the train left", "The bell rang after the train left.", "relation"),
    ],
)
def test_same_words_do_not_clear_reversed_facts_even_with_unanimous_support(phrase, answer, risk):
    assert risk in reviewed(phrase, answer).risks


def test_model_cannot_ignore_a_newly_verified_conflict_or_drop_other_warnings(monkeypatch):
    from edu_grader import reading_alignment

    monkeypatch.setattr(
        reading_alignment,
        "inspect_quantities",
        lambda *_: reading_alignment.QuantityComparison("conflict", "value"),
    )
    request, old = snapshot()
    for previous in ([], ["entity", "insufficient"]):
        old.points[0].risks = previous
        point = reconcile(request, old, facts(finding())).points[0]
        assert point.semantic.previous_risks == previous
        assert point.risks == [*previous, "quantity"] and point.reason == "needs_check"


@pytest.mark.parametrize(
    "phrase, answer",
    [
        ("a quarter of an hour before the show", "The show was 15 minutes later."),
        ("three hundred metres shorter", "The other route adds 300 metres."),
        ("two hours", "120 minutes."),
    ],
)
def test_conversions_need_both_verified_units_and_an_explicit_quantity_check(phrase, answer):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    assert not reviewed(phrase, answer).risks
    assert "quantity" in reviewed(phrase, answer, quantity="irrelevant").risks


def test_time_aliases_recover_the_original_clause_offsets_in_reverse_answer_order():
    rule = rubric(
        ("dawn", "above the bridge", "over the bridge"),
        ("noon", "below the dock", "under the dock"),
    )
    first = "At midday the dock was higher than the water"
    second = "At daybreak the bridge was lower than the water"
    request, old = snapshot(
        f"{first}, whereas {second}.",
        "At dawn the water was above the bridge. At noon it was below the dock.",
        rule,
    )
    result = reconcile(request, old, facts(finding(), finding(2)))
    for point, expected in zip(result.points, [second, first], strict=True):
        assert "ownership" in point.semantic.previous_risks
        assert not point.risks
        quote = point.semantic.answer_quote
        assert request.text[quote.start : quote.end] == expected


@pytest.mark.parametrize(
    "answer",
    [
        "At daybreak it was below the dock. At midday it was above the bridge.",
        "At daybreak and midday it was above the bridge.",
        "At midday it was above the bridge.",
    ],
)
def test_aliases_cannot_transfer_evidence_between_points(answer):
    rule = rubric(
        ("dawn", "above the bridge", "over the bridge"),
        ("noon", "below the dock", "under the dock"),
    )
    request, old = snapshot(
        answer, "At dawn it was above the bridge. At noon it was below the dock.", rule
    )
    result = reconcile(request, old, facts(finding(), finding(2)))
    assert all("ownership" in p.risks for p in result.points)


@pytest.mark.parametrize(
    "phrase,answer",
    [
        ("the fox chased the hare", "the hare chased the fox"),
        ("arrived before the bell", "arrived after the bell"),
    ],
)
def test_subject_labels_do_not_mask_relationship_reversals(phrase, answer):
    rule = rubric(("Morning", phrase, "another phrasing"), ("Evening", "the dog ran away", "fled"))
    request, old = snapshot(
        f"Morning: {answer}. Evening: the dog ran away.",
        f"Morning: {phrase}. Evening: the dog ran away.",
        rule,
    )
    result = reconcile(request, old, facts(finding(), finding(2)))
    assert "relation" in result.points[0].risks
    assert not result.points[1].risks


@pytest.mark.parametrize(
    "answer, protected",
    [
        ("The coach did not call the captain.", False),
        ("The captain was the one that got no call from the coach.", False),
        ("The captain did not call the coach.", True),
        ("The captain made no call to the coach.", True),
        ("The coach did not call the captain and never tried.", True),
    ],
)
def test_a_negative_question_can_require_a_negative_answer(answer, protected):
    request, old = snapshot(
        answer,
        "The coach did not call the captain.",
        rubric(("", "the captain", "team captain")),
        "Which player got no call from the coach?",
    )
    assert "negation" in old.points[0].risks
    point = reconcile(request, old, facts(finding())).points[0]
    assert bool(point.risks) == protected
    assert (
        "negation" in reconcile(request, old, facts(finding(action="irrelevant"))).points[0].risks
    )


@pytest.mark.parametrize(
    "answer, protected",
    [
        ("It was something that caused the lights to go out.", True),
        ("It was a power cut that caused the lights to go out.", False),
        ("An interrupted electricity supply.", False),
    ],
)
def test_a_repeated_question_needs_independent_detail_for_an_insufficient_point(answer, protected):
    request, old = snapshot(
        answer,
        "A power cut stopped the lights.",
        rubric(("", "A power cut", "a power outage")),
        "What caused the lights to go out?",
    )
    old.points[0].risks = ["insufficient"]
    result = reconcile(request, old, facts(finding())).points[0]
    assert bool(result.risks) == protected


def test_multiple_denials_remain_flagged_even_when_v2_only_reports_uncertainty():
    request, old = snapshot(
        "The coach did not call the captain or never tried.",
        "The coach did not call the captain.",
        rubric(("", "the captain", "team captain")),
        "Which player got no call from the coach?",
    )
    assert old.points[0].risks == ["uncertain"]
    assert reconcile(request, old, facts(finding())).points[0].risks == ["uncertain"]
