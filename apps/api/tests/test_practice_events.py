"""Replay from a strictly scoped frozen snapshot, without the database or a wall clock."""

from datetime import UTC, datetime, timedelta
from itertools import permutations
from uuid import uuid4

import pytest
from pydantic import ValidationError

from edu_grader_api.services.practice_events import PracticeEvent, replay
from edu_grader_api.services.practice_mastery import estimate, replay_mastery

NOW = datetime(2026, 7, 12, tzinfo=UTC)
DAY = timedelta(days=1)
SCOPE = dict(tenant_id=uuid4(), student_id=uuid4())
TARGET = dict(class_id=uuid4(), subject="english", objective_revision_id=uuid4())


def fact(**changes):
    payload = dict(
        **SCOPE,
        **TARGET,
        assignment_item_id=uuid4(),
        question_version_id=uuid4(),
        publication_id=uuid4(),
        attempt_answer_id=uuid4(),
        attempt_number=1,
        event_type="grade_published",
        decision_id=uuid4(),
        decision_version=0,
        decision="confirm",
        submitted_at=NOW - 2 * DAY,
        reviewed_at=NOW - DAY,
        published_at=NOW,
        score_ratio=1.0,
    )
    return PracticeEvent.model_validate(payload | changes)


def test_two_answers_in_one_grade_publication_are_distinct_and_retries_are_idempotent():
    a = fact()
    b = fact(publication_id=a.publication_id, score_ratio=0.5)
    c = fact(publication_id=a.publication_id, score_ratio=0.0)
    assert a.event_key != b.event_key != c.event_key
    expected = replay_mastery([a, b, c], **SCOPE, as_of=NOW)
    (result,) = expected.values()
    assert result.attempt_count == 3 and result.mastery_percent == 50
    assert result.model_version == "practice-mastery-v3" and result.evidence_level == "moderate"
    assert result.correction_count == 0 and result.review_in_days == 0 and result.review_due
    for order in permutations([a, b, c]):
        assert replay_mastery([*order, a, c, b], **SCOPE, as_of=NOW) == expected


def test_frozen_v1_payload_round_trips_and_rejects_sensitive_extras():
    original = fact()
    assert PracticeEvent.model_validate_json(original.model_dump_json()) == original
    with pytest.raises(ValidationError):
        original.score_ratio = 0
    with pytest.raises(ValidationError):
        fact(answer="never copy this into the event")


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": "practice-evidence-v99"},
        {"decision": "report_rule_problem"},
        {"score_ratio": float("nan")},
        {"score_ratio": 2.0},
        {"score_ratio": True},
        {"attempt_number": 2},
        {"event_type": "correction_published"},
        {"tenant_id": uuid4()},
        {"student_id": uuid4()},
    ],
)
def test_unknown_versions_corruption_and_scope_mixing_fail_closed(change):
    a = fact()
    with pytest.raises(ValueError):
        replay([a, a.model_copy(update=change)], **SCOPE, as_of=NOW)


def test_late_correction_replaces_original_with_no_double_counting():
    first = fact(score_ratio=0)
    adjusted = first.model_copy(
        update=dict(
            decision_id=uuid4(),
            decision="adjust_score",
            decision_version=1,
            score_ratio=0.5,
            reviewed_at=NOW + DAY,
        )
    )
    corrected = fact(
        assignment_item_id=first.assignment_item_id,
        question_version_id=first.question_version_id,
        attempt_number=2,
        event_type="correction_published",
        submitted_at=NOW + 2 * DAY,
        reviewed_at=NOW + 3 * DAY,
        published_at=NOW + 4 * DAY,
    )
    for order in permutations([first, adjusted, corrected]):
        assert replay(order, **SCOPE, as_of=NOW) == (first,)
        assert replay(order, **SCOPE, as_of=NOW + 3 * DAY) == (adjusted,)
        assert replay(order, **SCOPE, as_of=NOW + 4 * DAY) == (corrected,)
        (before,) = replay_mastery(order, **SCOPE, as_of=NOW + 3 * DAY).values()
        (after,) = replay_mastery([*order, corrected], **SCOPE, as_of=NOW + 4 * DAY).values()
        assert before.attempt_count == after.attempt_count == 1
        assert before.correction_count == 0 and after.correction_count == 1
        assert after.review_in_days is None and not after.review_due


def test_correction_discount_applies_to_evidence_only_and_expires_with_recency():
    def correction(score):
        return fact(
            submitted_at=NOW,
            reviewed_at=NOW,
            score_ratio=score,
            attempt_number=3,
            event_type="correction_published",
        )

    def state(events, when=NOW):
        (result,) = replay_mastery(events, **SCOPE, as_of=when).values()
        return result

    corrected = [correction(1), correction(1)]
    independent = fact(score_ratio=0, submitted_at=NOW, reviewed_at=NOW)
    mixed = [*corrected, independent]
    # Two half weights and one full weight are sufficient exactly at the boundary.
    result = state(mixed)
    assert (result.attempt_count, result.correction_count) == (3, 2)
    assert result.mastery_percent == 60 and result.review_in_days == 3
    assert state(mixed, NOW + DAY).review_in_days is None
    assert state([*corrected, correction(0)]).mastery_percent is None
    assert state([correction(1) for _ in range(5)]).evidence_level == "moderate"
    assert state([correction(1) for _ in range(10)]).evidence_level == "strong"
    # New independent work on the same version replaces the correction.
    newer = fact(
        question_version_id=corrected[0].question_version_id,
        submitted_at=NOW + DAY,
        reviewed_at=NOW + DAY,
        published_at=NOW + DAY,
    )
    fresh = state([newer, *mixed], NOW + DAY)
    assert (fresh.attempt_count, fresh.correction_count) == (3, 1)
    assert fresh.review_in_days == 3


def test_ambiguous_or_conflicting_retries_fail_even_if_superseded():
    a = fact()
    newer = a.model_copy(update=dict(decision_version=1, decision_id=uuid4()))
    for changes in (
        {"score_ratio": 0.0},
        {"objective_revision_id": uuid4()},
        {"publication_id": uuid4()},
    ):
        for order in permutations([a, newer, a.model_copy(update=changes)]):
            with pytest.raises(ValueError):
                replay(order, **SCOPE, as_of=NOW)


@pytest.mark.parametrize("field", ["submitted_at", "published_at", "reviewed_at"])
def test_as_of_excludes_future_inputs(field):
    assert replay_mastery([fact(**{field: NOW + DAY})], **SCOPE, as_of=NOW) == {}


def test_latest_distinct_work_only_groups_by_frozen_class_subject_and_revision():
    a = fact()
    repeat = fact(question_version_id=a.question_version_id, submitted_at=NOW - DAY, score_ratio=0)
    others = [
        fact(question_version_id=a.question_version_id, **change)
        for change in (
            dict(class_id=uuid4()),
            dict(objective_revision_id=uuid4()),
            dict(subject="mathematics"),
        )
    ]
    events = [*others, repeat, a]
    assert set(replay(events, **SCOPE, as_of=NOW)) == {repeat, *others}
    result = replay_mastery(events, **SCOPE, as_of=NOW)
    assert len(result) == 4
    assert all(s.attempt_count == 1 and s.mastery_percent is None for s in result.values())


def test_more_recent_scores_are_weighted_more_and_evidence_ages_without_inventing_mistakes():
    rows = [(NOW, 1.0), (NOW, 1.0), (NOW - 30 * DAY, 0.0)]
    en = estimate(rows, now=NOW, subject="english")
    math = estimate(rows, now=NOW, subject="mathematics")
    assert en.mastery_percent == 66.7 and en.mastery_percent > math.mastery_percent > 60
    after_week = estimate(rows, now=NOW + 7 * DAY, subject="english")
    assert after_week.mastery_percent == en.mastery_percent and after_week.review_due
    old = estimate(rows, now=NOW + 30 * DAY, subject="english")
    assert old.evidence_level == "limited" and old.level == "insufficient"
    assert old.mastery_percent is None and not old.review_due


def test_consistency_and_freshness_bound_evidence_level_independently_of_performance():
    for values, expected in [
        ([1] * 2, "limited"),
        ([1] * 4, "moderate"),
        ([1] * 5, "strong"),
        ([0] * 5, "strong"),
        ([1, 0, 1, 0, 1], "moderate"),
    ]:
        rows = [(NOW, x) for x in values]
        state = estimate(rows, now=NOW, subject="english")
        assert state.evidence_level == expected
    recent = [(NOW, 1)] * 6
    assert estimate(recent, now=NOW + 30 * DAY, subject="english").evidence_level == "moderate"
