import pytest

from edu_grader.english_dependencies import StaticSimilarity, UnavailableSimilarity
from edu_grader.english_orchestrator import NoopGrammarChecker, grade_english


def point(subject, evidence, *alternatives):
    return {
        "id": f"point-{evidence[:10]}",
        "subject": subject,
        "score": 0.5 if subject else 1,
        "evidence_phrases": [evidence],
        "alternatives": list(alternatives),
    }


PAIR = [
    point("Maya", "beside the garden gate", "next to the garden gate"),
    point("Leo", "under the kitchen window", "below the kitchen window"),
]
SINGLE = [
    point("", "keep the soil moist until she returned", "keep the soil damp until she came back")
]


def grade(answer, points=PAIR, similarity=None, **rule):
    result = grade_english(
        {
            "question_type": "E4",
            "policy_version": "3",
            "rule": {"scoring_points": points, **rule},
            "answer": {"answer": answer},
        },
        grammar_checker=NoopGrammarChecker(),
        similarity=similarity or StaticSimilarity(0.99),
    )
    assert result.decision == "needs_review"
    assert result.requires_review and result.confidence == 0
    assert result.max_score == 1
    return result


@pytest.mark.parametrize(
    ("answer", "score"),
    [
        ("Maya: beside the garden gate. Leo: under the kitchen window.", 1),
        (
            "Leo planted his under the kitchen window and Maya planted hers beside the garden gate.",
            1,
        ),
        ("Maya's mint was next to the garden gate, while Leo’s grew below the kitchen window.", 1),
        ("Maya: beside the garden gate.", 0.5),
        ("Leo: below the kitchen window.", 0.5),
        ("Maya beside the garden gate. Leo didn't plant his under the kitchen window.", 0.5),
        ("Maya: under the kitchen window. Leo: beside the garden gate.", 0),
        ("Maya: below the kitchen window. Leo: next to the garden gate.", 0),
        ("Maya: not beside the garden gate. Leo: not under the kitchen window.", 0),
        ("Maya: beside the garden gate. Maya: under the kitchen window.", 0),
        ("May: beside the garden gate. Leon: under the kitchen window.", 0),
        ("beside the garden gate and under the kitchen window", 0),
        ("Maya: beside the garden gate and under the kitchen window", 0),
        ("Maya: Leo planted beside the garden gate.", 0),
        ("Tom: Maya planted beside the garden gate.", 0),
        ("beside the garden gate", 0),
        ("where did Maya and Leo plant their mint?", 0),
        ("", 0),
    ],
)
def test_ownership_and_polarity(answer, score):
    assert grade(answer).score == score


def test_compact_labels_do_not_match_an_indefinite_article():
    points = [point("A", "a green box", "a green crate"), point("B", "a red box", "a red crate")]
    assert grade("A: a green box. B: a red box.", points).score == 1
    assert grade("A: a red box. B: a green box.", points).score == 0


@pytest.mark.parametrize(
    ("answer", "score"),
    [
        (
            "In the first half, the referee awarded a corner kick, while in the second half, he called a throw-in.",
            1,
        ),
        ("A throw-in in the second half and a corner kick in the first half.", 1),
        ("A corner kick in the second half and a throw-in in the first half.", 0),
    ],
)
def test_temporal_owner_before_and_after_the_fact(answer, score):
    points = [
        point("first half", "a corner kick", "a corner"),
        point("second half", "a throw-in", "a throw from the sideline"),
    ]
    assert grade(answer, points).score == score


def test_single_point_extractive_and_reviewed_synonym():
    assert grade("Keep the soil moist until she returned.", SINGLE).score == 1
    result = grade(
        "She hoped to keep the soil damp until she came back!", SINGLE, StaticSimilarity(-0.1)
    )
    assert result.score == 1
    assert result.signals[0]["reason"] == "alternative"
    assert result.signals[0]["matched_reference_index"] == 1
    assert grade("Not keep the soil moist until she returned.", SINGLE).score == 0
    assert grade("Keep the soil moist until she returned is false.", SINGLE).score == 0


def test_embedding_support_requires_preserved_content_and_dependency():
    points = [point("", "adjusted the telescope's focus", "focused the telescope")]
    answer = "He adjusted his telescope’s focus."
    high = grade(answer, points)
    assert high.score == 1
    assert high.signals[0]["reason"] == "supported_paraphrase"
    assert grade(answer, points, StaticSimilarity(0.1)).score == 0
    assert grade("He adjusted the focus of his telescope.", points).score == 1
    assert grade("He broke the telescope's focus", points).score == 0
    result = grade(answer, points, UnavailableSimilarity("Internal diagnostic"))
    assert result.score == 0 and result.criteria[0].code == "similarity_dependency"
    assert "Internal diagnostic" not in result.model_dump_json()


def test_extra_context_can_preserve_all_fact_words_but_reversal_cannot():
    points = [point("", "steered into the sheltered inlet", "sailed into the sheltered bay")]
    answer = "Inez steered the boat into the sheltered inlet."
    assert grade(answer, points).score == 1
    assert grade(answer, points, StaticSimilarity(0.81)).score == 0
    assert grade("Inez steered the boat into the rocky inlet.", points).score == 0
    points = [point("", "the dog chased the cat", "a dog ran after a cat")]
    assert grade("The cat chased the dog.", points).score == 0


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("She went east twice a day", 1),
        ("She went east three times a day", 0),
        ("She went west twice a day", 0),
        ("She went west or east twice a day", 0),
        ("She went east twice a day or 3 times", 0),
        ("She never went east twice a day", 0),
        ("She didn’t go east twice a day", 0),
        ("She did not not go east twice a day", 0),
        ("She went northeast twice a day", 0),
    ],
)
def test_protected_facts_even_with_high_similarity(answer, expected):
    assert grade(answer, [point("", "east twice a day", "east two times daily")]).score == expected


def test_a_negative_reference_is_a_fact_in_its_own_right():
    points = [point("", "read without disturbing others", "read quietly")]
    assert grade("To read without disturbing others", points).score == 1
    assert grade("To read while disturbing others", points).score == 0
    assert grade("Not read without disturbing others", points).score == 0


@pytest.mark.parametrize(
    "points",
    [
        [],
        [PAIR[0]],
        [*PAIR, SINGLE[0]],
        [PAIR[0], {**PAIR[1], "subject": "MAYA"}],
        [PAIR[0], {**PAIR[1], "id": PAIR[0]["id"]}],
        [{**SINGLE[0], "alternatives": []}],
        [{**SINGLE[0], "alternatives": [" "]}],
        [{**SINGLE[0], "score": True}],
        [{**SINGLE[0], "id": "x" * 41}],
        [{**SINGLE[0], "alternatives": ["x" * 181]}],
        [{**SINGLE[0], "evidence_phrases": ["x" * 181]}],
        [{**PAIR[0], "subject": "x" * 61}, PAIR[1]],
        [{**PAIR[0], "score": 0.3}, {**PAIR[1], "score": 0.7}],
    ],
)
def test_invalid_rule_stays_in_review(points):
    result = grade("beside the garden gate", points)
    assert result.criteria[0].code == "invalid_rule"
    assert result.score == 0
