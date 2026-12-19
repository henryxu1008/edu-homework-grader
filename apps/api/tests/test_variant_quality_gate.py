"""The same checks must run after a teacher edit and before either acceptance path."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from edu_grader_api.models import Base, ValidationRunStatus
from edu_grader_api.services.ai_question_review import (
    ReviewStateError,
    accept_review_draft,
    BatchAcceptanceItemInput,
    accept_review_batch,
)
from edu_grader_api.services.question_verification import VARIANT_CHECK_VERSION
from test_question_verification import (
    generation_draft,
    valid_m1_candidate,
    verify_current_revision,
    PassingGrader,
    finding_codes,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def mark_variant(draft):
    draft.job.distribution_json = {
        **draft.job.distribution_json,
        "variant_source": {"assignment_id": str(draft.id), "assignment_item_id": str(draft.job_id)},
    }


def test_self_consistent_wrong_arithmetic_is_blocked_only_for_variants(session):
    candidate = valid_m1_candidate("Calculate: 7 - 2.")
    candidate.update(
        explanation="Subtract two. Final answer: 4",
        verification_assertions={
            "final_answer_text": "4",
            "declared_max_score": 1,
            "final_answer_mathjson": None,
        },
    )
    draft = generation_draft(session, candidate_json=candidate, prompt_version="generator-v1")
    historical = verify_current_revision(session, draft=draft, grader_client=PassingGrader())
    assert historical.status is ValidationRunStatus.PASSED
    assert "variant_check" not in historical.feature_summary_json
    mark_variant(draft)
    checked = verify_current_revision(session, draft=draft, grader_client=PassingGrader())
    assert checked.status is ValidationRunStatus.BLOCKED
    assert checked.feature_summary_json["variant_check"] == VARIANT_CHECK_VERSION
    assert "variant_math_incorrect" in finding_codes(checked)


@pytest.mark.parametrize("batch", [True, False])
def test_old_validation_does_not_grandfather_a_variant(session, batch):
    draft = generation_draft(session, candidate_json=valid_m1_candidate("What is 2 + 2?"))
    verify_current_revision(session, draft=draft, grader_client=PassingGrader())
    mark_variant(draft)
    session.flush()
    with pytest.raises(ReviewStateError, match="validation_stale"):
        if batch:
            accept_review_batch(
                session,
                job=draft.job,
                actor=draft.job.teacher,
                items=[
                    BatchAcceptanceItemInput(
                        draft=draft, expected_revision_number=1, confirm_warnings=True
                    )
                ],
                idempotency_key="old-batch",
                request_digest="a" * 64,
            )
        else:
            accept_review_draft(session, draft, draft.job.teacher, 1, True)


@pytest.mark.parametrize(
    ("kind", "topic", "prompt", "rule", "code"),
    [
        (
            "E1",
            "Irregular simple past",
            "Give the base verb: They swam.",
            {"accepted_answers": ["swim"]},
            "variant_target_mismatch",
        ),
        (
            "E4",
            "Compare two details",
            "How did the umbrellas differ?",
            {
                "scoring_points": [
                    {"id": "one", "score": 1, "evidence_phrases": ["red umbrella", "blue umbrella"]}
                ]
            },
            "variant_reading_incomplete",
        ),
    ],
)
def test_english_variant_checks_run_in_workflow(session, kind, topic, prompt, rule, code):
    candidate = dict(
        question_type=kind,
        policy_version="2",
        prompt=prompt,
        rule_json=rule,
        knowledge_point=topic,
        explanation="Final answer: A red umbrella and a blue umbrella.",
        reading_material="A red umbrella and a blue umbrella." if kind == "E4" else None,
    )
    draft = generation_draft(session, candidate_json=candidate, allowed_question_types=[kind])
    mark_variant(draft)
    draft.job.curriculum_objective_revision.objective.knowledge_point = topic
    run = verify_current_revision(session, draft=draft, grader_client=PassingGrader())
    assert code in finding_codes(run)


@pytest.mark.parametrize("batch", [True, False])
def test_paired_reading_variant_requires_fresh_grounding_before_acceptance(session, batch):
    from test_variant_reading import _linked

    candidate = _linked()
    draft = generation_draft(session, candidate_json=candidate, allowed_question_types=["E4"])
    mark_variant(draft)
    draft.job.curriculum_objective_revision.objective.knowledge_point = "Compare two details"
    run = verify_current_revision(session, draft=draft, grader_client=PassingGrader())
    assert run.feature_summary_json["variant_check"] == "variant-reading-pairs-v1"
    run.feature_summary_json = {"variant_check": VARIANT_CHECK_VERSION}
    run.status = ValidationRunStatus.PASSED
    session.flush()
    with pytest.raises(ReviewStateError, match="validation_stale"):
        if batch:
            accept_review_batch(
                session,
                job=draft.job,
                actor=draft.job.teacher,
                items=[
                    BatchAcceptanceItemInput(
                        draft=draft, expected_revision_number=1, confirm_warnings=True
                    )
                ],
                idempotency_key="reading-stale-batch",
                request_digest="b" * 64,
            )
        else:
            accept_review_draft(session, draft, draft.job.teacher, 1, True)
