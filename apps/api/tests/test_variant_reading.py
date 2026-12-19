from unittest.mock import Mock

import pytest
from edu_grader.english_dependencies import StaticSimilarity
from edu_grader.english_orchestrator import NoopGrammarChecker, grade_english

from edu_grader_api.services.questions import GradeResult
from edu_grader_api.services.variant_reading import verify_reading
from edu_grader_api.services.verification_budget import BudgetedGraderClient, VerificationBudget


class LocalGrader:
    """Use the real E4 orchestrator locally. High similarity must never bypass review."""

    def __init__(self):
        self.calls = []

    def grade(self, question_type, rule_json, answer_json, *, policy_version=None):
        assert answer_json["format"] == "text-v1"
        result = grade_english(
            {
                "question_type": question_type,
                "policy_version": policy_version,
                "rule": rule_json,
                "answer": {"answer": answer_json["text"]},
            },
            grammar_checker=NoopGrammarChecker(),
            similarity=StaticSimilarity(0.99),
        )
        self.calls.append((answer_json["text"], result.decision, result.score))
        return GradeResult(
            decision=result.decision,
            score=result.score,
            evidence=result.model_dump(mode="json"),
            grader_version="local-e4",
        )


def _point(*phrases, score=1, name="detail"):
    return {"id": name, "score": score, "evidence_phrases": list(phrases)}


def _comparison():
    # E4-06-1, corrected by separating the two facts.
    return {
        "question_type": "E4",
        "policy_version": "2",
        "knowledge_point": "Compare two details",
        "prompt": "What was different about the umbrellas?",
        "reading_material": (
            "Mia packed a red umbrella for the rainy walk. "
            "Noah packed a blue umbrella for the sunny walk."
        ),
        "explanation": "Compare colors.\nFinal answer: Mia packed a red umbrella and Noah packed a blue umbrella.",
        "rule_json": {
            "scoring_points": [
                _point("red umbrella", score=0.5, name="mia"),
                _point("blue umbrella", score=0.5, name="noah"),
            ]
        },
    }


def test_two_sided_comparison_awards_partial_scores_on_the_whole_rule():
    grader = LocalGrader()
    candidate = _comparison()
    assert verify_reading(candidate, grader) is None
    assert grader.calls == [
        ("Mia packed a red umbrella and Noah packed a blue umbrella.", "needs_review", 1),
        ("red umbrella", "needs_review", 0.5),
        ("blue umbrella", "needs_review", 0.5),
    ]


def test_real_comparison_grouped_as_alternatives_is_rejected_only_for_new_variants():
    candidate = _comparison()
    rule = {"scoring_points": [_point("red umbrella", "blue umbrella")]}
    candidate["rule_json"] = rule
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_incomplete"
    assert not grader.calls
    old = grader.grade(
        "E4", rule, {"format": "text-v1", "text": "red umbrella"}, policy_version="2"
    )
    assert (old.decision, old.score) == ("needs_review", 1)


@pytest.mark.parametrize(
    ("topic", "question"),
    [
        ("Compare two details", "What did Mia pack?"),
        ("Change over time", "What happened in the library?"),
        ("Reading", "What changed between Tuesday and Friday?"),
        ("Reading", "What was different about the umbrellas?"),
        ("阅读", "比较两人的雨伞有何不同？"),
    ],
)
def test_both_objective_and_question_can_require_multiple_facts(topic, question):
    candidate = _comparison() | {"knowledge_point": topic, "prompt": question}
    candidate["rule_json"] = {"scoring_points": [_point("red umbrella")]}
    assert verify_reading(candidate, LocalGrader()) == "variant_reading_incomplete"


def test_sequence_does_not_accept_the_given_action_as_answer():
    # E4-03-2. The old rubric gave a full point for repeating the question.
    candidate = {
        "question_type": "E4",
        "policy_version": "2",
        "knowledge_point": "Sequence of events",
        "prompt": "What happened immediately before Omar turned off the lamp?",
        "reading_material": (
            "Omar sat beside his bed and finished reading his comic book. "
            "Then he turned off the lamp and placed the comic on the nightstand."
        ),
        "explanation": "Read the preceding step. Final answer: He finished reading his comic.",
        "rule_json": {
            "scoring_points": [_point("finished reading his comic", "turned off the lamp")]
        },
    }
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_incomplete"
    candidate["rule_json"] = {"scoring_points": [_point("turned off the lamp")]}
    echoed = candidate | {"explanation": "Final answer: He turned off the lamp."}
    assert verify_reading(echoed, grader) == "variant_reading_inconsistent"
    echoed["rule_json"] = {"scoring_points": [_point("he turned off the lamp")]}
    assert verify_reading(echoed, grader) == "variant_reading_inconsistent"
    assert not grader.calls
    candidate["rule_json"] = {"scoring_points": [_point("finished reading his comic")]}
    assert verify_reading(candidate, grader) is None
    assert grader.calls == [("He finished reading his comic.", "needs_review", 1)]


def test_sequence_question_cannot_substitute_a_different_name_for_the_passage_actor():
    # E4-03-1. Even an individually valid answer and phrase cannot fix the wrong name.
    candidate = {
        "question_type": "E4",
        "policy_version": "2",
        "knowledge_point": "Sequence of events",
        "prompt": "What happened immediately after Nina tied her shoelaces?",
        "reading_material": (
            "Mina sat on a park bench and tied her shoelaces before the race began. "
            "Then she stood up from the bench and joined the other runners at the starting line."
        ),
        "explanation": "Final answer: She stood up from the bench.",
        "rule_json": {"scoring_points": [_point("stood up from the bench")]},
    }
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_inconsistent"
    candidate["prompt"] = "What happened immediately after Mina tied her shoelaces?"
    assert verify_reading(candidate, grader) is None


def test_negative_evidence_cannot_also_cover_the_positive_time_point():
    # E4-05-1. The word "no" by itself does not make independent scoring anchors.
    candidate = _comparison() | {
        "prompt": "What changed between Tuesday and Friday?",
        "knowledge_point": "Change over time",
        "reading_material": (
            "On Tuesday there was a quiet reading corner. On Friday there was no quiet reading corner."
        ),
        "explanation": "Final answer: A quiet reading corner on Tuesday, no quiet reading corner on Friday.",
        "rule_json": {
            "scoring_points": [
                _point("quiet reading corner", name="before", score=0.5),
                _point("no quiet reading corner", name="after", score=0.5),
            ]
        },
    }
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_inconsistent"
    assert not grader.calls


def test_correct_location_example_tolerates_whitespace_case_and_terminal_punctuation():
    # E4-04-2.
    candidate = {
        "question_type": "E4",
        "policy_version": "2",
        "knowledge_point": "Location detail",
        "prompt": "Where did Jordan find the blue glue?",
        "reading_material": (
            "He checked the shelves by the sink. That was where he finally saw the glue bottle."
        ),
        "explanation": "The last sentence refers back to the shelves.\nFinal answer: On the shelves by the sink.",
        "rule_json": {"scoring_points": [_point("THE shelves   by the sink!")]},
    }
    assert verify_reading(candidate, LocalGrader()) is None


def test_full_but_unscorable_model_answer_requires_a_better_example_not_a_grader_change():
    candidate = _comparison()
    paraphrase = "Mia’s umbrella was red, and Noah’s umbrella was blue."
    candidate["explanation"] = "Compare the colors. Final answer: " + paraphrase
    grader = LocalGrader()
    result = grader.grade(
        "E4", candidate["rule_json"], {"format": "text-v1", "text": paraphrase}, policy_version="2"
    )
    assert (result.decision, result.score) == ("needs_review", 0)
    assert verify_reading(candidate, grader) == "variant_reading_inconsistent"


@pytest.mark.parametrize(
    "example",
    ["", "Compare the colors.", "Final answer:  ", "Final answer: red\nFinal answer: blue"],
)
def test_missing_or_ambiguous_example_is_incomplete(example):
    assert (
        verify_reading(_comparison() | {"explanation": example}, LocalGrader())
        == "variant_reading_incomplete"
    )


def test_anchors_must_be_independent_and_grounded_in_the_passage():
    candidate = _comparison()
    candidate["rule_json"]["scoring_points"][1]["evidence_phrases"] = ["umbrella"]
    assert verify_reading(candidate, LocalGrader()) == "variant_reading_inconsistent"
    candidate = _comparison()
    candidate["reading_material"] = "Mia packed a red umbrella. Noah packed a blue umbrellaStand."
    assert verify_reading(candidate, LocalGrader()) == "variant_reading_inconsistent"


@pytest.mark.parametrize(
    ("decision", "score", "evidence"),
    [
        ("auto_accepted", 1, {}),
        ("needs_review", True, {}),
        ("needs_review", float("nan"), {}),
        ("needs_review", float("inf"), {}),
        ("needs_review", 0, {"feedback": [{"type": "dependency"}]}),
        ("needs_review", 1, {"requires_review": False}),
        ("needs_review", 1, {"max_score": 2}),
    ],
)
def test_invalid_or_degraded_grader_response_is_unverified(decision, score, evidence):
    grader = Mock()
    grader.grade.return_value = GradeResult(decision, score, evidence, "test")
    assert verify_reading(_comparison(), grader) == "variant_reading_unverified"
    assert grader.grade.call_count == 1


@pytest.mark.parametrize("score", [False, 0, -1, 0.4, 1, float("nan"), float("inf")])
def test_invalid_rubric_cannot_trigger_grading(score):
    candidate = _comparison()
    candidate["rule_json"]["scoring_points"][0]["score"] = score
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_incomplete"
    assert not grader.calls


@pytest.mark.parametrize(("score", "calls"), [(0.5, 1), (1, 2)])
def test_probe_rejects_too_little_for_full_answers_or_too_much_for_half_answers(score, calls):
    grader = Mock()
    grader.grade.return_value = GradeResult("needs_review", score, {}, "test")
    assert verify_reading(_comparison(), grader) == "variant_reading_inconsistent"
    assert grader.grade.call_count == calls


def test_existing_timeout_budget_stops_further_probes():
    clock = iter([0, 0, 0, 2])
    budget = VerificationBudget(total_seconds=1, clock=lambda: next(clock))
    grader = LocalGrader()
    assert (
        verify_reading(_comparison(), BudgetedGraderClient(grader, budget))
        == "variant_reading_unverified"
    )
    assert budget.terminal
    assert len(grader.calls) == 1


def test_probes_are_bounded_even_if_the_candidate_tries_to_add_more_points():
    candidate = _comparison()
    facts = [f"item {i}" for i in range(6)]
    candidate["reading_material"] = ", ".join(facts)
    candidate["explanation"] = "Final answer: " + ", ".join(facts)
    points = [_point(fact, name=fact, score=1 / 6) for fact in facts]
    candidate["rule_json"]["scoring_points"] = points
    grader = LocalGrader()
    assert verify_reading(candidate, grader) is None
    assert len(grader.calls) == 7
    points.append(_point("item 7", score=1 / 7))
    assert verify_reading(candidate, grader) == "variant_reading_incomplete"
    assert len(grader.calls) == 7


def _linked():
    value = _comparison()
    value["policy_version"] = "3"
    for point, subject, name in zip(
        value["rule_json"]["scoring_points"], ("Mia", "Noah"), ("red", "blue"), strict=True
    ):
        point.update(subject=subject, alternatives=[f"{name} parasol"])
    return value


def test_linked_comparison_requires_separate_roles_and_rejects_swapped_facts():
    from edu_grader_api.policies import validate_policy
    from edu_grader_api.services.questions import _e4_evidence_text

    candidate = _linked()
    rule = candidate["rule_json"]
    assert not validate_policy("E4", "3", rule)
    assert validate_policy("E4", "2", rule)
    assert validate_policy("E4", "3", _comparison()["rule_json"])
    grader = LocalGrader()
    assert verify_reading(candidate, grader) is None
    scores = {text: score for text, _, score in grader.calls}
    assert scores["Mia: red umbrella."] == 0.5
    assert scores["Noah: blue parasol."] == 0.5
    assert scores["Mia: blue umbrella. Noah: red umbrella."] == 0
    assert scores["Mia: not red umbrella. Noah: not blue umbrella."] == 0
    assert scores[candidate["prompt"]] == 0
    assert all(decision == "needs_review" for _, decision, _ in grader.calls)
    example = _e4_evidence_text(rule)
    assert (
        grader.grade("E4", rule, {"format": "text-v1", "text": example}, policy_version="3").score
        == 1
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("subject", "Noah"),
        ("subject", "Mila"),
        ("subject", ""),
        ("subject", "ia"),
        ("alternatives", ["blue parasol"]),
        ("alternatives", ["Red umbrella!"]),
        ("alternatives", ["Mia wore red"]),
        ("alternatives", [" "]),
        ("alternatives", []),
        ("score", 0.6),
    ],
)
def test_malformed_linked_points_never_reach_grader(field, value):
    candidate = _linked()
    candidate["rule_json"]["scoring_points"][0][field] = value
    grader = LocalGrader()
    assert verify_reading(candidate, grader) is not None
    assert not grader.calls


def test_linked_example_cannot_assign_a_real_phrase_to_the_wrong_person():
    candidate = _linked()
    candidate["explanation"] = (
        "Final answer: Mia packed a blue umbrella. Noah packed a red umbrella."
    )
    assert verify_reading(candidate, LocalGrader()) == "variant_reading_inconsistent"


def test_rubric_and_demonstration_cannot_agree_on_the_same_reversed_pairing():
    candidate = _linked()
    a, b = candidate["rule_json"]["scoring_points"]
    a["subject"], b["subject"] = b["subject"], a["subject"]
    candidate["explanation"] = (
        "Final answer: Mia packed a blue umbrella. Noah packed a red umbrella."
    )
    grader = LocalGrader()
    assert verify_reading(candidate, grader) == "variant_reading_inconsistent"
    assert not grader.calls


@pytest.mark.parametrize(
    "passage",
    [
        "Noah packed a blue umbrella, while Mia packed a red umbrella.",
        "Mia packed a red umbrella and Noah packed a blue umbrella.",
        "A blue umbrella belonged to Noah; a red umbrella belonged to Mia.",
        "Mia: red umbrella. Noah: blue umbrella.",
        "Mia and Noah packed a red umbrella and a blue umbrella, respectively.",
        "Mia and Noah went hiking. Noah's blue umbrella was new, but Mia's red umbrella was old.",
    ],
)
def test_grounded_pairs_follow_passage_clauses_in_either_order(passage):
    assert verify_reading(_linked() | {"reading_material": passage}, LocalGrader()) is None


@pytest.mark.parametrize(
    "passage",
    [
        "Noah packed a red umbrella, while Mia packed a blue umbrella.",
        "Mia and Noah packed a blue umbrella and a red umbrella, respectively.",
        "Mia and Noah packed a red umbrella and a blue umbrella.",
        "Mia and Noah arrived. A red umbrella and a blue umbrella were by the door.",
        "Mia packed a red umbrella. Noah packed a blue umbrella. Noah also had a red umbrella.",
        "Mia and Noah arrived. Mia packed a red umbrella. The blue umbrella was ready.",
    ],
)
def test_conflicting_or_unattributed_evidence_cannot_validate_a_pair(passage):
    grader = LocalGrader()
    assert verify_reading(_linked() | {"reading_material": passage}, grader) == (
        "variant_reading_inconsistent"
    )
    assert not grader.calls


def test_temporal_labels_can_follow_the_fact_or_precede_an_introductory_comma():
    candidate = _linked()
    candidate["knowledge_point"] = "Change over time"
    candidate["reading_material"] = (
        "At 2:30, they chose a blue umbrella, whereas they used a red umbrella at 1:15."
    )
    candidate["explanation"] = (
        "Final answer: At 1:15 they used a red umbrella. At 2:30 they chose a blue umbrella."
    )
    a, b = candidate["rule_json"]["scoring_points"]
    a["subject"], b["subject"] = "at 1:15", "at 2:30"
    assert verify_reading(candidate, LocalGrader()) is None
    candidate["reading_material"] = (
        "At 1:15, they chose a blue umbrella, whereas they used a red umbrella at 2:30."
    )
    assert verify_reading(candidate, LocalGrader()) == "variant_reading_inconsistent"


def test_linked_legacy_substring_grader_cannot_approve_new_comparisons():
    candidate = _linked()

    class SwappedGrader(LocalGrader):
        def grade(self, question_type, rule_json, answer_json, *, policy_version=None):
            if answer_json["text"] == "Mia: blue umbrella. Noah: red umbrella.":
                return GradeResult(
                    decision="needs_review",
                    score=1.0,
                    evidence={"requires_review": True},
                    grader_version="old",
                )
            return super().grade(
                question_type, rule_json, answer_json, policy_version=policy_version
            )

    assert verify_reading(candidate, SwappedGrader()) == "variant_reading_inconsistent"


@pytest.mark.parametrize(
    "link",
    [
        "before",
        "after",
        "when",
        "once",
        "until",
        "and then",
        "because",
        "since",
        "as",
        "so",
        "although",
        "however",
        "therefore",
        "whenever",
    ],
)
def test_ground_independent_clauses_without_permitting_swapped_evidence(link):
    value = _linked()
    value["reading_material"] = f"Mia packed a red umbrella {link} Noah packed a blue umbrella."
    assert verify_reading(value, LocalGrader()) is None
    value["reading_material"] = f"Mia packed a blue umbrella {link} Noah packed a red umbrella."
    grader = LocalGrader()
    assert verify_reading(value, grader) == "variant_reading_inconsistent"
    assert not grader.calls


@pytest.mark.parametrize(
    "passage",
    [
        "Mia packed a red umbrella and Noah packed a blue umbrella before Noah left.",
        "After Mia arrived, Mia packed a red umbrella while Noah packed a blue umbrella.",
        "Mia packed a red umbrella, Noah packed a blue umbrella, and Mia took her red umbrella home.",
        "Mia packed a red umbrella and Noah left before Noah packed a blue umbrella.",
        "A red umbrella belonged to Mia, while a blue umbrella belonged to Noah, who waved at Mia.",
    ],
)
def test_repeated_subjects_do_not_conflate_independent_clauses(passage):
    assert verify_reading(_linked() | {"reading_material": passage}, LocalGrader()) is None


@pytest.mark.parametrize(
    "passage",
    [
        "Mia packed a red umbrella and Noah packed a blue umbrella before Noah took a red umbrella.",
        "After Mia arrived, Mia packed a blue umbrella and Noah packed a red umbrella.",
        "Mia left and Noah packed a blue umbrella before Noah left.",
    ],
)
def test_repeated_subjects_do_not_mask_conflicts_or_missing_support(passage):
    assert (
        verify_reading(_linked() | {"reading_material": passage}, LocalGrader())
        == "variant_reading_inconsistent"
    )


@pytest.mark.parametrize(
    "aside",
    [", who travelled with Noah,", ", whose friend was Noah,", " (with Noah)", " — unlike Noah —"],
)
def test_context_in_asides_does_not_replace_the_main_subject(aside):
    for first, second, expected in [
        ("red", "blue", None),
        ("blue", "red", "variant_reading_inconsistent"),
    ]:
        passage = f"Mia{aside} packed a {first} umbrella. Noah packed a {second} umbrella."
        assert verify_reading(_linked() | {"reading_material": passage}, LocalGrader()) == expected


def test_never_silently_drop_contradictory_evidence_in_asides():
    passage = (
        "Mia, who saw Noah with a red umbrella, packed a red umbrella. Noah packed a blue umbrella."
    )
    assert (
        verify_reading(_linked() | {"reading_material": passage}, LocalGrader())
        == "variant_reading_inconsistent"
    )
