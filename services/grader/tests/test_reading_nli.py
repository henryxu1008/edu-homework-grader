import pytest

from edu_grader.english_dependencies import EnglishDependencyError, StaticSimilarity
from edu_grader.reading import ReadingRule, grade_reading
from edu_grader.reading_nli import grade_trial


def rubric(*facts):
    return ReadingRule.model_validate(
        {
            "scoring_points": [
                dict(
                    id=str(i),
                    score=1 / len(facts),
                    subject=subject,
                    evidence_phrases=[anchor],
                    alternatives=[alternative],
                )
                for i, (subject, anchor, alternative) in enumerate(facts)
            ]
        }
    )


class Model:
    def __init__(self, values=(0.96, 0.3)):
        self.calls = []
        self.values = values

    def scores(self, premise, hypotheses):
        self.calls.append((premise, hypotheses))
        if self.values is None:
            raise EnglishDependencyError("do not disclose")
        return list(self.values)


SIMILAR = StaticSimilarity(0.7)
SINGLE = rubric(("", "the bell rope had snapped", "the rope on the bell broke"))
PAIR = rubric(
    ("Maya", "beside the gate", "by the gate"), ("Leo", "under the window", "beneath the window")
)
ANSWER = "The cord used to ring the bell had broken."


def test_inference_only_after_other_checks_and_never_finalizes():
    model = Model()
    base = grade_reading(SINGLE, ANSWER, SIMILAR)
    assert base.score == 0
    result = grade_trial(SINGLE, ANSWER, SIMILAR, model, baseline=base)
    assert result.score == 1 and result.decision == "needs_review" and result.requires_review
    assert result.criteria[0].evidence == "supported_entailment"
    assert result.signals[0]["entailment"] == 0.96
    assert base.score == 0 and not base.criteria[0].passed
    assert len(model.calls) == 1 and model.calls[0][0].startswith("The cord")
    assert "cord" not in result.model_dump_json()


@pytest.mark.parametrize("scores", [None, [], [True, 0], [float("nan"), 1], [1.01, 0], [-0.1, 1]])
def test_failed_inference_must_not_award_or_leak(scores):
    result = grade_trial(SINGLE, ANSWER, SIMILAR, Model(scores))
    assert result.score == 0 and result.requires_review
    assert result.signals[0]["nli_unavailable"]
    assert "disclose" not in result.model_dump_json()


def test_low_confidence_or_missing_model_does_not_add_credit():
    assert grade_trial(SINGLE, ANSWER, SIMILAR, Model((0.94, 0.94))).score == 0
    assert grade_trial(SINGLE, ANSWER, SIMILAR, None).score == 0
    model = Model()
    assert grade_trial(SINGLE, ANSWER, StaticSimilarity(-1), model).score == 0
    assert not model.calls


@pytest.mark.parametrize(
    ("rule", "answer"),
    [
        (PAIR, "Leo stood beside the gate. Maya stood under the window."),
        (PAIR, "Maya and Leo were next to the gate."),
        (PAIR, "Somebody stood next to the gate."),
        (SINGLE, "It is not true that the bell rope had snapped."),
        (SINGLE, "The cord had not broken."),
        (SINGLE, "Did the cord break?"),
        (SINGLE, "Perhaps the cord had broken."),
        (rubric(("", "went east twice", "travelled east two times")), "He went west twice."),
        (rubric(("", "went east twice", "travelled east two times")), "He went east three times."),
        (rubric(("", "the dog chased the cat", "a dog chased a cat")), "The cat chased the dog."),
    ],
)
def test_model_cannot_overrule_protected_facts(rule, answer):
    model = Model((1, 1))
    result = grade_trial(rule, answer, SIMILAR, model)
    assert result.score == 0 and result.requires_review
    assert not model.calls


@pytest.mark.parametrize(
    ("rule", "answer"),
    [
        (SINGLE, "It could not ring because the bell rope had snapped."),
        (
            rubric(
                ("", "the same basket had been counted twice", "the basket was counted two times")
            ),
            "They took off two points because the same basket had been counted twice.",
        ),
    ],
)
def test_effect_can_carry_its_own_negation_or_quantity(rule, answer):
    model = Model()
    assert grade_reading(rule, answer, SIMILAR).score == 0
    result = grade_trial(rule, answer, SIMILAR, model)
    assert result.score == 1 and result.requires_review
    assert result.criteria[0].evidence == "cause_phrase"
    assert not model.calls


@pytest.mark.parametrize(
    "answer",
    [
        "It could not ring because the bell rope had not snapped.",
        "It was not because the bell rope had snapped.",
        "It was false because the bell rope had snapped.",
    ],
)
def test_negation_of_cause_is_still_a_conflict(answer):
    model = Model()
    assert grade_trial(SINGLE, answer, SIMILAR, model).score == 0
    assert not model.calls


def test_half_credit_stays_bound_to_an_owner():
    model = Model()
    result = grade_trial(PAIR, "Maya stood next to the gate.", SIMILAR, model)
    assert result.score == 0.5
    assert result.criteria[0].passed and not result.criteria[1].passed
    assert len(model.calls) == 1 and model.calls[0][0].startswith("Maya")


def test_shared_subject_does_not_trigger_model_if_it_cannot_be_split_safely():
    model = Model((1, 1))
    answer = "Maya and Leo stood beneath the window."
    baseline = grade_reading(PAIR, answer, SIMILAR)
    trial = grade_trial(PAIR, answer, SIMILAR, model)
    assert trial == baseline
    assert not model.calls
