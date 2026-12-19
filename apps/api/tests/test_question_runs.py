from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

from edu_grader_api.db import Base
from edu_grader_api.models import (
    GradingPolicy,
    Question,
    QuestionTestCase,
    QuestionVersion,
    Role,
    Tenant,
    TestRunStatus as RunStatus,
    User,
    VersionStatus,
)
from edu_grader_api.services.questions import (
    PublishConflict,
    QuestionVersionStateError,
    publish_question_version,
    run_question_tests,
    update_draft,
)


@dataclass(frozen=True)
class FakeGradeResult:
    decision: str
    score: float
    evidence: dict[str, object]
    grader_version: str = "fake-grader-1"


class FakeGraderClient:
    def grade(
        self,
        question_type: str,
        rule_json: dict[str, object],
        answer_json: dict[str, object],
        *,
        policy_version: str | None = None,
    ) -> FakeGradeResult:
        return FakeGradeResult(**answer_json["result"])


@pytest.fixture
def draft_with_cases() -> Iterator[tuple[Session, QuestionVersion]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        tenant = Tenant(slug="pilot", name="Pilot School")
        teacher = User(
            tenant=tenant,
            role=Role.TEACHER,
            display_name="Teacher",
            work_email="teacher@pilot.example",
        )
        policy = GradingPolicy(question_type="M1", policy_version="1", json_schema={})
        question = Question(tenant=tenant, created_by_user=teacher, title="Addition")
        draft = QuestionVersion(
            question=question,
            version_number=1,
            status=VersionStatus.DRAFT,
            prompt="What is 2 + 3?",
            question_type="M1",
            grading_policy=policy,
            rule_json={"expected": 5},
            created_by_user=teacher,
        )
        session.add_all([tenant, teacher, policy, question, draft])
        session.flush()
        for category, decision, score in (
            ("correct", "auto_accepted", 1),
            ("incorrect", "auto_rejected", 0),
            ("empty", "auto_rejected", 0),
            ("boundary", "auto_accepted", 1),
        ):
            session.add(
                QuestionTestCase(
                    question_version=draft,
                    category=category,
                    answer_json={
                        "result": {
                            "decision": decision,
                            "score": score,
                            "evidence": {"category": category},
                        }
                    },
                    expected_decision=decision,
                    expected_score=score,
                    expected_evidence_json={"category": category},
                )
            )
        session.commit()

        yield session, draft


def test_passing_complete_test_run_is_required_before_publishing(draft_with_cases) -> None:
    session, draft = draft_with_cases
    with pytest.raises(PublishConflict):
        publish_question_version(session, draft, actor_user_id=draft.created_by_user_id)

    run = run_question_tests(session, draft, trigger="manual", grader_client=FakeGraderClient())
    session.commit()
    published = publish_question_version(session, draft, actor_user_id=draft.created_by_user_id)

    assert run.status is RunStatus.PASSED
    assert len(run.case_runs) == 4
    assert all(case_run.passed for case_run in run.case_runs)
    assert published.status is VersionStatus.PUBLISHED


@pytest.mark.parametrize(
    "change",
    ["prompt", "material", "content", "answer", "expectation", "added_case", "legacy_run"],
)
def test_passing_run_must_match_current_inputs(draft_with_cases, change: str) -> None:
    session, draft = draft_with_cases
    actor = draft.created_by_user_id
    run = run_question_tests(session, draft, trigger="manual", grader_client=FakeGraderClient())
    session.commit()
    case = draft.test_cases[0]
    if change == "prompt":
        update_draft(session, draft, actor_user_id=actor, prompt="What is 4 + 1?")
    elif change == "material":
        update_draft(
            session, draft, actor_user_id=actor, prompt=draft.prompt, reading_material="Read this."
        )
    elif change == "content":
        draft.content_json = {**draft.content_json, "metadata": {"grade": "8"}}
    elif change == "answer":
        case.answer_json = {**case.answer_json, "text": "changed"}
    elif change == "expectation":
        case.expected_evidence_json = {"changed": True}
    elif change == "added_case":
        session.add(
            QuestionTestCase(
                question_version=draft,
                category="extra",
                answer_json=case.answer_json,
                expected_decision=case.expected_decision,
                expected_score=case.expected_score,
                expected_evidence_json=case.expected_evidence_json,
            )
        )
    else:
        run.input_digest = None

    with pytest.raises(PublishConflict, match="rerun tests"):
        publish_question_version(session, draft, actor_user_id=actor)
    assert draft.status is VersionStatus.DRAFT
    assert run.status is RunStatus.PASSED
    retest = run_question_tests(session, draft, trigger="manual", grader_client=FakeGraderClient())
    if change == "expectation":
        assert retest.status is RunStatus.FAILED
        with pytest.raises(PublishConflict, match="passing test run"):
            publish_question_version(session, draft, actor_user_id=actor)
    else:
        assert retest.status is RunStatus.PASSED
        assert (
            publish_question_version(session, draft, actor_user_id=actor).status
            is VersionStatus.PUBLISHED
        )


def test_stale_session_rechecks_inputs_and_published_state(draft_with_cases) -> None:
    session, draft = draft_with_cases
    actor = draft.created_by_user_id
    run_question_tests(session, draft, trigger="manual", grader_client=FakeGraderClient())
    # Simulate a writer changing a row after the ORM loaded the version.
    session.execute(
        update(QuestionVersion)
        .where(QuestionVersion.id == draft.id)
        .values(rule_json={"expected": 6})
        .execution_options(synchronize_session=False)
    )
    assert draft.rule_json == {"expected": 5}
    with pytest.raises(PublishConflict, match="rerun tests"):
        publish_question_version(session, draft, actor_user_id=actor)
    session.execute(
        update(QuestionVersion)
        .where(QuestionVersion.id == draft.id)
        .values(status=VersionStatus.PUBLISHED)
        .execution_options(synchronize_session=False)
    )
    assert draft.status is VersionStatus.DRAFT
    with pytest.raises(QuestionVersionStateError, match="only draft"):
        update_draft(session, draft, actor_user_id=actor, prompt="Too late")
