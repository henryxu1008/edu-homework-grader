"""Offline linked-evidence checks with a reviewer that marks every dimension aligned."""

import json

import pytest
from test_reading_nli import rubric
from test_semantic_review import facts, finding, snapshot

from edu_grader.semantic_review import content_for, reconcile

TEAMS = "The Lions lost their semifinal. The Falcons won their final."
DAYS = "Mia packed gloves on Tuesday, a day after she packed boots."


def teams(answer=TEAMS, naming="is called"):
    return snapshot(
        answer,
        f"North {naming} the Falcons. South plays as the Lions. "
        "The Falcons won the final. The Lions lost the semifinal.",
        rubric(
            ("North", f"{naming} the Falcons", "won the final"),
            ("South", "plays as the Lions", "lost the semifinal"),
        ),
        "How did North and South each do?",
    )


def days(answer=DAYS):
    return snapshot(
        answer,
        "On Monday Mia packed boots. The following day she packed gloves.",
        rubric(
            ("Monday", "packed boots", "put boots in her bag"),
            ("Tuesday", "packed gloves", "put gloves in her bag"),
        ),
        "What did Mia pack on Monday and Tuesday?",
    )


def single():
    return snapshot(
        "North won the final.",
        "North is called the Falcons. The Falcons won the final.",
        rubric(("", "The Falcons won the final", "won the championship")),
        "What happened to North?",
    )


def supported_quote(request, point):
    assert point.reason == "semantic_support" and not point.risks
    quote = point.semantic.answer_quote
    return request.text[quote.start : quote.end]


@pytest.mark.parametrize("naming", ["is called", "is also known as"])
def test_reversed_alias_order_preserves_the_exact_action_for_each_team(naming):
    request, old = teams(naming=naming)
    assert all("ownership" in p.risks for p in old.points)
    result = reconcile(request, old, facts(finding(1, [1, 3]), finding(2, [2, 4])))
    assert [supported_quote(request, p) for p in result.points] == [
        "The Falcons won their final",
        "The Lions lost their semifinal",
    ]


def test_named_teams_can_use_actions_reported_under_their_aliases():
    request, old = teams("North won the final. South lost the semifinal.")
    result = reconcile(request, old, facts(finding(1, [1, 3]), finding(2, [2, 4])))
    assert [supported_quote(request, p) for p in result.points] == [
        "North won the final",
        "South lost the semifinal",
    ]


@pytest.mark.parametrize(
    "answer, flagged",
    [
        ("The Lions won the final. The Falcons lost the semifinal.", [0, 1]),
        ("North lost the final. South lost the semifinal.", [0]),
    ],
)
def test_aliases_do_not_hide_swapped_teams_or_a_reversed_result(answer, flagged):
    request, old = teams(answer)
    result = reconcile(request, old, facts(finding(1, [1, 3]), finding(2, [2, 4])))
    assert [
        i for i, p in enumerate(result.points) if p.reason == "needs_check" and p.risks
    ] == flagged


def test_single_action_can_cite_the_preceding_alias_definition():
    request, old = single()
    (point,) = reconcile(request, old, facts(finding(1, [2, 1]))).points
    assert supported_quote(request, point) == request.text
    assert [request.reading_material[s.start : s.end] for s in point.semantic.source_quotes] == [
        "North is called the Falcons.",
        "The Falcons won the final.",
    ]


def test_one_day_after_resolves_both_actions_without_transferring_their_quotes():
    request, old = days()
    assert all("ownership" in p.risks for p in old.points)
    monday, tuesday = reconcile(request, old, facts(finding(1, [1, 2]), finding(2, [2, 1]))).points
    assert supported_quote(request, monday) in {"a day after she packed boots", "she packed boots"}
    assert supported_quote(request, tuesday) == "Mia packed gloves on Tuesday"


@pytest.mark.parametrize(
    "answer",
    [
        "Mia packed boots on Tuesday, a day after she packed gloves.",
        "Mia packed gloves on Tuesday, two days after she packed boots.",
    ],
)
def test_day_link_rejects_swapped_objects_and_changed_duration(answer):
    request, old = days(answer)
    result = reconcile(request, old, facts(finding(1, [1, 2]), finding(2, [2, 1])))
    assert all(p.reason == "needs_check" and p.risks for p in result.points)


@pytest.mark.parametrize(
    "case, findings, index",
    [
        (teams, facts(finding(1, [1, 4]), finding(2, [2, 4])), 0),
        (single, facts(finding(1, [2])), 0),
        (days, facts(finding(1, [1, 2]), finding(2, [2])), 1),
    ],
)
def test_each_point_needs_its_own_connecting_citation(case, findings, index):
    request, old = case()
    try:
        result = reconcile(request, old, findings)
    except ValueError:
        return  # Invalid evidence attribution triggers atomic v2 fallback.
    point = result.points[index]
    assert point.reason == "needs_check" and point.risks


@pytest.mark.parametrize("sentence", ["She rang the bell.", "As a result the bell rang."])
def test_explicit_back_reference_needs_the_antecedent_and_preserves_model_findings(sentence):
    request, old = snapshot(
        sentence,
        "Dana reached the tower. " + sentence,
        rubric(("", sentence[:-1], "a bell was sounded")),
        "What happened at the tower?",
    )

    point = json.loads(content_for(request, old))["points"][0]
    assert point["required_lines"] == [1, 2]
    missing = reconcile(request, old, facts(finding(1, [2]))).points[0]
    assert missing.semantic.status == "insufficient"
    assert "insufficient" in missing.risks and missing.semantic.checks.action == "aligned"
    proven = reconcile(request, old, facts(finding(1, [2, 1]))).points[0]
    assert supported_quote(request, proven) == sentence


def test_an_explicit_day_alone_can_answer_one_of_two_points():
    request, old = days("Mia packed gloves on Tuesday.")
    result = reconcile(request, old, facts(finding(1, [1]), finding(2, [1, 2])))
    assert result.points[0].risks and not result.points[1].risks


def test_duplicate_alias_references_remain_ambiguous():
    request, old = snapshot(
        "North won the final.",
        "North is called the Falcons. South is also called the Falcons. The Falcons won the final.",
        rubric(("", "The Falcons won the final", "won the championship")),
        "What happened to North?",
    )
    assert reconcile(request, old, facts(finding(1, [3, 1, 2]))).points[0].risks


@pytest.mark.parametrize(
    "continuation,ids",
    [
        ("The Foxes played on Monday. The Foxes won.", [1]),
        ("Aspen is called the Foxes. The Foxes won on Monday.", [1, 3]),
        ("The Foxes did not win on Monday.", [1, 2]),
    ],
)
def test_a_name_is_not_enough_to_verify_the_action(continuation, ids):
    request, old = snapshot(
        "Linden did win on Monday.",
        "Linden is called the Foxes. " + continuation,
        rubric(("", "Linden is called the Foxes", "Linden won")),
        "Which team won on Monday?",
    )
    point = reconcile(request, old, facts(finding(1, ids))).points[0]
    assert point.reason == "needs_check" and "insufficient" in point.risks


@pytest.mark.parametrize("extra", ["", " The Falcons lost the final. The Lions won."])
@pytest.mark.parametrize(
    "prompt",
    [
        "What are North and South called?",
        "What are the names of North and South?",
        "What nicknames do North and South use?",
    ],
)
def test_names_are_complete_facts_when_the_question_requests_names(extra, prompt):
    answer = "North is called the Falcons. South is called the Lions."
    request, old = snapshot(
        answer,
        answer + extra,
        rubric(
            ("North", "is called the Falcons", "the Falcons"),
            ("South", "is called the Lions", "the Lions"),
        ),
        prompt,
    )
    result = reconcile(request, old, facts(finding(1, [1]), finding(2, [2])))
    assert [supported_quote(request, p) for p in result.points] == [
        "North is called the Falcons",
        "South is called the Lions",
    ]


def test_naming_question_cannot_transfer_a_name_between_teams():
    request, old = snapshot(
        "North is called the Lions. South is called the Falcons.",
        "North is called the Falcons. South is called the Lions.",
        rubric(
            ("North", "is called the Falcons", "the Falcons"),
            ("South", "is called the Lions", "the Lions"),
        ),
        "What are North and South called?",
    )
    result = reconcile(request, old, facts(finding(1, [1]), finding(2, [2])))
    assert all(p.reason == "needs_check" for p in result.points)


@pytest.mark.parametrize(
    "source,answer,prompt,supported",
    [
        ("won the final without conceding a goal", "won the final", "How did North do?", True),
        (
            "won the final but did not win the cup",
            "won the final",
            "How did North do in the final?",
            True,
        ),
        (
            "did not win the final without conceding a goal",
            "won the final",
            "How did North do?",
            False,
        ),
        (
            "won the final without conceding a goal",
            "did not win the final",
            "How did North do?",
            False,
        ),
        (
            "won the final without conceding a goal",
            "conceded a goal",
            "Did North concede a goal?",
            False,
        ),
        (
            "won the final without conceding a goal",
            "won the final",
            "Did North win without conceding a goal?",
            False,
        ),
    ],
)
def test_linked_polarity_is_scoped_to_the_requested_action(source, answer, prompt, supported):
    request, old = snapshot(
        f"North {answer}.",
        f"North is called the Falcons. The Falcons {source}.",
        rubric(("", "North is called the Falcons", "won the final")),
        prompt,
    )
    point = reconcile(request, old, facts(finding(1, [1, 2]))).points[0]
    assert (point.semantic.status == "supported") == supported


@pytest.mark.parametrize(
    "action,claim,reference",
    [
        ("won 3 medals", "won 9 medals", "is called the Falcons"),
        ("won the final", "did not win the final", "won the final"),
        ("won the final but did not win the cup", "did not win the final", "is called the Falcons"),
    ],
)
def test_reviewing_an_alias_checks_the_action_even_when_the_original_risk_was_only_ownership(
    action, claim, reference
):
    request, old = snapshot(
        f"The Falcons {claim}. The Lions lost their semifinal.",
        f"North is called the Falcons. South plays as the Lions. The Falcons {action}. The Lions lost the semifinal.",
        rubric(
            ("North", reference, "won their final"),
            ("South", "plays as the Lions", "lost the semifinal"),
        ),
        "How did North and South each do?",
    )
    assert old.points[0].risks == ["ownership"]
    first, second = reconcile(request, old, facts(finding(1, [1, 3]), finding(2, [2, 4]))).points
    assert first.reason == "needs_check"
    assert set(first.risks) == {"ownership", "insufficient"}
    assert not second.risks


@pytest.mark.parametrize(
    "claim, supported",
    [
        ("2 silver medals and 3 gold medals", True),
        ("two silver medals and three gold medals", True),
        ("2 gold medals and 3 silver medals", False),
        ("3 silver medals and 2 gold medals", False),
        ("2 gold medals and 3 silver medals overall", False),
        ("3 gold medals and 9 silver medals", False),
    ],
)
def test_linked_counts_keep_their_referents_without_converters(monkeypatch, claim, supported):
    import sys

    monkeypatch.setitem(sys.modules, "pint", None)
    request, old = snapshot(
        f"North won {claim}.",
        "North is called the Falcons. The Falcons won 3 gold medals and 2 silver medals.",
        rubric(("", "North is called the Falcons", "won medals")),
        "What did North win?",
    )
    point = reconcile(request, old, facts(finding(1, [1, 2]))).points[0]
    assert (point.semantic.status == "supported") == supported


@pytest.mark.parametrize(
    "asked,claim,supported",
    [
        ("gold", "3 gold medals", True),
        ("silver", "2 silver medals", True),
        ("gold", "three", True),
        ("gold", "3 gold medals and 2 silver medals", True),
        ("gold", "2 gold medals", False),
        ("gold", "2 silver medals", False),
        ("gold", "3 gold medals and 9 silver medals", False),
        ("gold and silver", "3 gold medals", False),
        ("gold and silver", "2 silver medals and 3 gold medals", True),
    ],
)
def test_linked_counts_follow_the_question_scope(monkeypatch, asked, claim, supported):
    import sys

    monkeypatch.setitem(sys.modules, "pint", None)
    request, old = snapshot(
        f"North won {claim}.",
        "North is called the Falcons. The Falcons won 3 gold medals and 2 silver medals.",
        rubric(("", "North is called the Falcons", "won medals")),
        f"How many {asked} medals did North win?",
    )
    point = reconcile(request, old, facts(finding(1, [1, 2]))).points[0]
    assert (point.semantic.status == "supported") == supported


def test_source_bundles_bind_to_the_question_and_the_correct_point():
    from edu_grader.semantic_review import decode_findings, response_schema

    request, old = teams()
    content = content_for(request, old)
    refs = json.loads(content)["points"]
    assert refs[0]["citation_options"][0] == "1+3"
    assert refs[1]["citation_options"][0] == "2+4"
    raw = [
        dict(
            point=i,
            line_set=ref["citation_options"][0],
            answer_fit="complete",
            checks=finding()["checks"],
        )
        for i, ref in enumerate(refs, 1)
    ]
    result = decode_findings(content, json.dumps({"points": raw}))
    assert [v.source_ids for v in result.points] == [[1, 3], [2, 4]]
    schema = response_schema(content)["$defs"]["LineDecision"]["properties"]["line_set"]
    assert "1+3" in schema["enum"] and "2+4" in schema["enum"]
    for invalid in ("2+4", "1+3+3", "1", "9", ""):
        with pytest.raises(ValueError):
            decode_findings(
                content, json.dumps({"points": [raw[0] | {"line_set": invalid}, raw[1]]})
            )
    with pytest.raises(ValueError):
        decode_findings(content, json.dumps({"points": raw[1:]}))


def test_retrieval_uses_the_question_and_not_the_answer():
    material = "The shop called its old van the Rocket. A gate was locked. The Rocket carried the tent. The wind dropped."
    rule = rubric(("", "carried the tent", "delivered a tent"))

    def options(text):
        return json.loads(
            content_for(*snapshot(text, material, rule, "What did the old van carry?"))
        )["points"][0]["citation_options"]

    assert options("The tent.")[0] == "1+3"
    assert options("The tent.") == options("The wind dropped.")


@pytest.mark.parametrize("fit", ["wrong", "uncertain", "missing"])
def test_positive_dimensions_cannot_supply_missing_or_reversed_claims(fit):
    from edu_grader.semantic_review import Findings, decode_findings

    request, old = teams()
    content = content_for(request, old)
    raw = [
        dict(point=1, answer_fit=fit, line_set="1+3", checks=finding()["checks"]),
        dict(point=2, answer_fit="complete", line_set="2+4", checks=finding()["checks"]),
    ]
    result = decode_findings(content, json.dumps({"points": raw}))
    cached = result.model_dump()
    assert Findings.from_cache(content, cached) == result
    first, second = reconcile(request, old, result).points
    assert first.semantic.status == "insufficient" and "insufficient" in first.risks
    assert second.semantic.status == "supported" and not second.risks
    del cached["points"][0]["answer_fit"]
    with pytest.raises(ValueError, match="Invalid answer assessment"):
        Findings.from_cache(content, cached)


def test_topical_words_do_not_crowd_out_an_alternative_evidence_path():
    material = (
        "The garden adjoined the hotel. A hotel guide described the garden. "
        "Pupils volunteered there. The pupils collected herbs."
    )
    request, old = snapshot(
        "Herbs.",
        material,
        rubric(("", "collected herbs", "picked herbs")),
        "What did the garden volunteers from the hotel gather?",
    )
    choices = json.loads(content_for(request, old))["points"][0]["citation_options"]
    assert {"1+3+4", "2+3+4", "1+2+4"} <= set(choices)
    assert "4" not in choices
    assert all("4" in item.split("+") for item in choices)


@pytest.mark.parametrize("definition", ["Ari was the medal winner.", "The medal winner was Ari."])
def test_unique_title_is_evidence_for_a_named_action_across_a_distractor(definition):
    request, old = snapshot(
        "A toy plane.",
        f"{definition} A dog slept outside. Ari repaired a toy plane.",
        rubric(("", "a toy plane", "a model plane")),
        "What did the medal winner repair?",
    )
    point = json.loads(content_for(request, old))["points"][0]
    assert point["required_lines"] == [1, 3]
    assert set(point["citation_options"]) == {"1+3", "1+2+3"}
    missing = reconcile(request, old, facts(finding(1, [2, 3])))
    assert missing.points[0].semantic.status == "insufficient"
    assert not reconcile(request, old, facts(finding(1, [1, 3]))).points[0].risks


def test_shared_title_is_not_a_unique_identity_and_pronouns_are_not_names():
    for definition, ambiguous in (
        ("Kai was the medal winner.", True),
        ("She was the medal winner.", False),
    ):
        request, old = snapshot(
            "A toy plane.",
            f"Ari was the medal winner. {definition} Ari repaired a toy plane.",
            rubric(("", "a toy plane", "a model plane")),
            "What did the medal winner repair?",
        )
        point = reconcile(request, old, facts(finding(1, [1, 3]))).points[0]
        assert bool(point.risks) is ambiguous


def test_direct_name_in_the_question_needs_no_extra_title_evidence():
    request, old = snapshot(
        "A toy plane.",
        "Ari was the medal winner. A dog slept outside. Ari repaired a toy plane.",
        rubric(("", "a toy plane", "a model plane")),
        "What did Ari, the medal winner, repair?",
    )
    assert "required_lines" not in json.loads(content_for(request, old))["points"][0]


def _evidence_path(request, old, index=0):
    from edu_grader.reading_links import link_passage
    from edu_grader.semantic_review import _lines

    return link_passage(request, old, _lines(request.reading_material)).paths[index]


@pytest.mark.parametrize(
    "amount,claim,conflict",
    [
        ("1/4", "25%", False),
        ("25%", "1/4", False),
        ("1/4", "75%", True),
        ("25%", "25", True),
    ],
)
def test_linked_quantity_compares_literal_slices_from_the_action_and_answer(
    amount, claim, conflict
):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    from edu_grader.reading import _words

    assertion = f"The Owls received {amount} of the funds."
    request, old = snapshot(
        f"Hill received {claim} of the funds.",
        f"Hill is called the Owls. The hall closed. {assertion}",
        rubric(("", "Hill is called the Owls", "received a share")),
        "What share did Hill receive?",
    )
    path = _evidence_path(request, old)
    assert path.assertion == assertion and path.assertion_line == 3
    assert path.incomplete([1, 3], _words(request.text), raw_claim=request.text) is conflict
    assert path.incomplete([1, 2], _words(request.text), raw_claim=request.text)

    from edu_grader.semantic_review import Findings

    old.points[0].risks = ["quantity"]
    wire = content_for(request, old)
    cached = Findings.from_cache(
        wire, {"points": [finding(1, [1, 3]) | {"answer_fit": "complete"}]}
    )
    result = reconcile(request, old, cached).points[0]
    assert bool(result.risks) is conflict
    assert result.semantic.previous_risks == ["quantity"]


def test_title_and_name_link_in_either_direction_without_licensing_unrelated_citations():
    request, old = snapshot(
        "A copper lantern.",
        "The curator polished a copper lantern. A dog slept. Dana was the curator.",
        rubric(("", "a copper lantern", "a lamp")),
        "What did Dana polish?",
    )
    path = _evidence_path(request, old)
    assert path.required == {1, 3}
    assert not path.incomplete([3, 1], "copper lantern")
    assert path.incomplete([1, 2, 3], "copper lantern")
    assert path.incomplete([1, 2], "copper lantern")


@pytest.mark.parametrize("reverse", [False, True])
def test_distinctive_entities_can_prove_a_unique_two_hop_connection(reverse):
    lines = [
        "Petra found a compass.",
        "The compass opened the cabinet.",
        "The cabinet held a silver ring.",
    ]
    if reverse:
        lines.reverse()
    request, old = snapshot(
        "A silver ring.",
        " ".join([*lines, "A visitor waited outside."]),
        rubric(("", "a silver ring", "silver jewelry")),
        "What treasure did Petra uncover?",
    )
    ref = json.loads(content_for(request, old))["points"][0]
    assert ref["required_lines"] == [1, 2, 3] and ref["citation_options"] == ["1+2+3"]
    path = _evidence_path(request, old)
    assert path.incomplete([1, 3], "silver ring")
    assert not path.incomplete([3, 2, 1], "silver ring")


def test_competing_bridges_are_ranked_without_forcing_a_single_interpretation():
    request, old = snapshot(
        "A silver ring.",
        "Petra found a compass and a key. The compass pointed to a chest. "
        "The key opened a cabinet. A silver ring lay between the chest and the cabinet.",
        rubric(("", "a silver ring", "silver jewelry")),
        "What treasure did Petra uncover?",
    )
    ref = json.loads(content_for(request, old))["points"][0]
    assert "required_lines" not in ref
    assert {"1+2+4", "1+3+4"} <= set(ref["citation_options"])
    assert ref["citation_options"][0] in {"1+2+4", "1+3+4"}


@pytest.mark.parametrize("extra", ["", "She checked the lock. "])
def test_pronoun_chains_retain_all_dependencies_even_when_the_wire_budget_is_exceeded(extra):
    request, old = snapshot(
        "A silver ring.",
        f"Nell arrived. {extra}She opened the case. She took a silver ring.",
        rubric(("", "a silver ring", "silver jewelry")),
        "What did Nell take?",
    )
    path = _evidence_path(request, old)
    assert path.required == set(range(1, path.anchor + 1))
    assert path.incomplete([path.anchor - 1, path.anchor], "silver ring")
    ref = json.loads(content_for(request, old))["points"][0]
    assert all(1 <= len(ids.split("+")) <= 3 for ids in ref["citation_options"])
    if extra:
        assert path.incomplete([2, 3, 4], "silver ring")


def test_bridge_ownership_is_per_point_even_with_a_shared_predicate():
    request, old = snapshot(
        "Ada found pears. Sol found plums.",
        "Ada took the basket. Sol took the crate. The basket contained pears. "
        "The crate contained plums.",
        rubric(
            ("Ada", "contained pears", "found pears"), ("Sol", "contained plums", "found plums")
        ),
        "What did Ada and Sol each find?",
    )
    first, second = json.loads(content_for(request, old))["points"]
    assert first["required_lines"] == [1, 3] and second["required_lines"] == [2, 4]
    assert _evidence_path(request, old).incomplete([2, 3], "pears")
    assert not _evidence_path(request, old, 1).incomplete([2, 4], "plums")
