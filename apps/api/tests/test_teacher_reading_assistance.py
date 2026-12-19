"""Teacher-only E4 assistance is transient and cannot mutate grading state."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import func, select

from edu_grader_api.models import (
    AuditLog,
    ExternalContentReference,
    GradingRun,
    PrivacyRequest,
    PrivacyRequestStatus,
    PrivacyRequestType,
    ReviewDecision,
    ReviewTask,
    ReviewTaskStatus,
    StudentGuardianConsent,
    User,
)
from edu_grader_api.services import reading_assistance
from edu_grader_api.services.assignments import get_student_assignment, save_answer, submit_attempt
from edu_grader_api.services.questions import GradeResult
from edu_grader_api.settings import settings
from test_assignments import authorize, published_e4_assignment_for_student
from test_assignments import client as _assignment_client
from test_assignments import session as _assignment_session


RULE = {
    "scoring_points": [
        {
            "id": "p1",
            "subject": "Mia",
            "evidence_phrases": ["red umbrella"],
            "alternatives": ["red parasol"],
            "score": 0.5,
        },
        {
            "id": "p2",
            "subject": "Noah",
            "evidence_phrases": ["blue umbrella"],
            "alternatives": ["blue parasol"],
            "score": 0.5,
        },
    ]
}
ANSWER = {
    "format": "text-v1",
    "text": "Mia packed a crimson parasol. Noah packed a green umbrella.",
}
MATCH = {"code": "p1", "reason": "supported_entailment", "risks": []}
CHECK = {"code": "p2", "reason": "needs_check", "risks": ["entity"]}
EVIDENCE = {
    "model": "cross-encoder/nli-deberta-v3-small",
    "requires_review": True,
    "points": [CHECK, MATCH],
}


@pytest.fixture
def session():
    yield from _assignment_session.__wrapped__()


@pytest.fixture
def client(session, monkeypatch):
    yield from _assignment_client.__wrapped__(session, monkeypatch)


@pytest.fixture
def task(session, monkeypatch):
    monkeypatch.setattr(settings, "reading_assist_enabled", True)
    student, _, assignment, item, version = published_e4_assignment_for_student(session)
    version.grading_policy.policy_version = "3"
    version.rule_json = RULE
    ids = dict(tenant_id=student.tenant_id, student_id=student.id)
    _, attempt = get_student_assignment(session, **ids, assignment_id=assignment.id)
    save_answer(
        session,
        **ids,
        attempt_id=attempt.id,
        assignment_item_id=item.id,
        answer_json=ANSWER,
        expected_version=0,
    )
    grader = Mock()
    grader.grade.return_value = GradeResult(
        decision="needs_review",
        score=0,
        grader_version="fixture",
        evidence={"max_score": 1, "requires_review": True},
    )
    submit_attempt(
        session,
        **ids,
        assignment_id=assignment.id,
        idempotency_key=str(uuid4()),
        grader_client=grader,
    )
    session.commit()
    return session.scalar(select(ReviewTask))


@pytest.fixture
def upstream(monkeypatch):
    post = Mock(
        return_value=httpx.Response(
            200, json=EVIDENCE, request=httpx.Request("POST", "http://localhost/")
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    return post


def _teacher(task):
    return task.attempt_answer.attempt.assignment.created_by_user


def _detail(client, task):
    return client.get(
        f"/v1/review-tasks/{task.id}", headers=authorize(client, _teacher(task))
    ).json()


def _assist(client, task, user=None, body=None):
    return client.post(
        f"/v1/review-tasks/{task.id}/reading-assistance",
        headers=authorize(client, user or _teacher(task)),
        json={"version": task.version} if body is None else body,
    )


def test_snapshot_only_facts_bound_by_code_no_grade_or_audit_writes(
    client, session, task, upstream
):
    task.attempt_answer.answer_json = {"format": "text-v1", "text": "Later edit"}
    task.grading_run.question_version.rule_json = {}
    session.commit()
    before = _detail(client, task)
    assert before["reading_assist_available"] is True
    assert before["answer"] == ANSWER
    assert before["grading"]["score"] == 0
    upstream.assert_not_called()
    audit_count = select(func.count()).select_from(AuditLog)
    count = session.scalar(audit_count)
    response = _assist(client, task)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == EVIDENCE | {
        "task_id": str(task.id),
        "version": 0,
        "points": [
            MATCH | {"subject": "Mia", "evidence": "red umbrella"},
            CHECK | {"subject": "Noah", "evidence": "blue umbrella"},
        ],
    }
    upstream.assert_called_once_with(
        f"{settings.grader_base_url.rstrip('/')}/v1/assist/reading",
        json={"rule": RULE, "text": ANSWER["text"]},
        timeout=settings.grader_request_timeout_seconds,
    )
    assert _detail(client, task) == before
    assert not session.new and not session.dirty
    assert session.scalar(audit_count) == count
    assert session.scalar(select(ReviewDecision)) is None
    assert session.scalars(select(GradingRun)).all() == [task.grading_run]


def test_no_risks_still_requires_teacher_review_and_never_returns_scores(client, task, upstream):
    upstream.return_value = httpx.Response(
        200,
        json=EVIDENCE | {"points": [MATCH, MATCH | {"code": "p2", "reason": "phrase"}]},
        request=httpx.Request("POST", "http://localhost/"),
    )
    before = _detail(client, task)
    response = _assist(client, task)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"task_id", "version", "model", "requires_review", "points"}
    assert data["requires_review"] is True
    assert len(data["points"]) == 2
    for point in data["points"]:
        assert set(point) == {"code", "reason", "risks", "subject", "evidence"}
        assert point["risks"] == []
    assert before["status"] == "open"
    assert _detail(client, task) == before


def test_scoped_to_assigned_teacher_and_same_tenant(client, session, task, upstream):
    student = task.attempt_answer.attempt.student
    other = session.scalar(select(User).where(User.oidc_subject == "unassigned"))
    assert other and _assist(client, task, user=other).status_code == 404
    assert _assist(client, task, user=student).status_code == 404
    task.attempt_answer.attempt.tenant_id = uuid4()
    session.commit()
    assert _assist(client, task).status_code == 404
    upstream.assert_not_called()


@pytest.mark.parametrize("restriction", ["missing_consent", "privacy"])
def test_restriction_blocks_teacher_processing(client, session, task, upstream, restriction):
    student = task.attempt_answer.attempt.student
    if restriction == "missing_consent":
        session.delete(session.get(StudentGuardianConsent, student.id))
    else:
        session.add(
            PrivacyRequest(
                student_id=student.id,
                tenant_id=student.tenant_id,
                request_type=PrivacyRequestType.ERASURE,
                status=PrivacyRequestStatus.LEGAL_HOLD,
                reason="hold",
                requested_by_user_id=_teacher(task).id,
            )
        )
    session.commit()
    assert _detail(client, task)["reading_assist_available"] is False
    assert _assist(client, task).status_code == 403
    upstream.assert_not_called()


def test_disabled_and_version_conflict_do_not_invoke_grader(client, task, upstream, monkeypatch):
    assert _assist(client, task, body={"version": 1}).status_code == 409
    monkeypatch.setattr(settings, "reading_assist_enabled", False)
    assert _detail(client, task)["reading_assist_available"] is False
    assert _assist(client, task).status_code == 503
    upstream.assert_not_called()


@pytest.mark.parametrize("case", ["legacy", "closed", "superseded", "other_type"])
def test_only_current_open_e4_v3_tasks_are_eligible(client, session, task, upstream, case):
    if case == "legacy":
        task.grading_run.policy_version = "2"
    elif case == "closed":
        task.status = ReviewTaskStatus.RESOLVED
    elif case == "other_type":
        task.grading_run.question_version.question_type = "E1"
    else:
        task.superseded_by_task_id = uuid4()
    session.commit()
    assert _detail(client, task)["reading_assist_available"] is False
    assert _assist(client, task).status_code == 409
    upstream.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [{}, {"version": True}, {"version": "0"}, {"version": 0, "text": "changed"}, {"version": -1}],
)
def test_only_an_integer_version_is_accepted(client, task, upstream, body):
    assert _assist(client, task, body=body).status_code == 422
    upstream.assert_not_called()


@pytest.mark.parametrize("case", ["pii", "forbidden_rule", "host"])
def test_do_not_send_identity_or_use_untrusted_host(
    client, session, monkeypatch, task, upstream, case
):
    if case == "pii":
        task.grading_run.answer_snapshot_json = ANSWER | {"text": "student@example.org"}
    elif case == "host":
        monkeypatch.setattr(settings, "grader_base_url", "https://external.invalid/")
    else:
        task.grading_run.rule_snapshot_json = RULE | {"student_id": str(uuid4())}
    session.commit()
    response = _assist(client, task)
    assert response.status_code == 503 and "student@example.org" not in response.text
    upstream.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"requires_review": False},
        {"requires_review": 1},
        {"suggested_score": None},
        {"suggested_score": 1},
        {"max_score": 1},
        {"confidence": 0.997},
        {"model": "unknown"},
        {"answer": "private"},
        {"points": [MATCH, MATCH]},
        {"points": [MATCH]},
        {"points": [MATCH, CHECK | {"code": "unexpected"}]},
        {"points": [MATCH, CHECK | {"score": None}]},
        {"points": [MATCH, CHECK | {"risks": []}]},
        {"points": [MATCH, CHECK | {"risks": ["private"]}]},
        {"points": [MATCH, CHECK | {"risks": ["entity", "entity"]}]},
        {"points": [MATCH, CHECK | {"evidence": "private"}]},
        {"points": [MATCH, CHECK | {"subject": "private"}]},
        {"points": [MATCH | {"reason": "private"}, CHECK]},
        {"points": [MATCH | {"max_score": 0.5}, CHECK]},
        {"points": [MATCH | {"score": 0.5}, CHECK]},
        {"points": [MATCH | {"confidence": 0.997}, CHECK]},
        {"points": [MATCH | {"risks": ["entity"]}, CHECK]},
    ],
)
def test_invalid_processor_evidence_is_sanitized(client, task, upstream, changes):
    upstream.return_value = httpx.Response(
        200, json=EVIDENCE | changes, request=httpx.Request("POST", "http://localhost/")
    )
    response = _assist(client, task)
    assert response.status_code == 503
    assert response.json() == {"detail": "reading assistance unavailable"}
    assert _detail(client, task)["decisions"] == []


def test_timeout_keeps_manual_review_available(client, task, upstream):
    upstream.side_effect = httpx.ReadTimeout("private")
    response = _assist(client, task)
    assert response.status_code == 503 and "private" not in response.text
    assert _detail(client, task)["status"] == "open"


@pytest.mark.parametrize("change", ["version", "consent"])
def test_revoke_stale_evidence_after_inference(client, session, task, upstream, change):
    def changed(*args, **kwargs):
        assert not session.in_transaction()
        if change == "version":
            task.version += 1
        else:
            session.delete(
                session.get(StudentGuardianConsent, task.attempt_answer.attempt.student_id)
            )
        session.commit()
        return upstream.return_value

    upstream.side_effect = changed
    assert _assist(client, task).status_code == (409 if change == "version" else 403)


def _source(task, **overrides):
    defaults = dict(
        question_version_id=task.grading_run.question_version_id,
        tenant_scope_id=task.attempt_answer.attempt.tenant_id,
        provider="licensed",
        external_id=str(uuid4()),
        source_version="v1",
        content_hash="a" * 64,
        license_code="private",
        license_snapshot_json={"private": "provider terms"},
        allow_persist=True,
        allow_student_display=True,
        allow_ai_processing=True,
        allow_redistribution=False,
    )
    return ExternalContentReference(**(defaults | overrides))


NOW = datetime(2026, 7, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    "restriction",
    [
        {"allow_ai_processing": False},
        {"tenant_scope_id": uuid4()},
        {"contract_expires_at": NOW},
        {"contract_expires_at": NOW - timedelta(seconds=1)},
    ],
)
def test_any_restricted_source_disables_analysis_but_not_manual_review(
    session, client, task, upstream, monkeypatch, restriction
):
    monkeypatch.setattr(reading_assistance, "utc_now", lambda: NOW)
    session.add_all([_source(task), _source(task, **restriction)])
    session.commit()
    detail = _detail(client, task)
    assert detail["reading_assist_available"] is False
    assert detail["answer"] == ANSWER and detail["status"] == "open"
    response = _assist(client, task)
    assert response.status_code == 403
    assert response.json() == {"detail": "data processing restricted"}
    upstream.assert_not_called()


def test_valid_source_rights_do_not_disclose_license_details(
    session, client, task, upstream, monkeypatch
):
    monkeypatch.setattr(reading_assistance, "utc_now", lambda: NOW)
    session.add_all([_source(task), _source(task, contract_expires_at=NOW + timedelta(seconds=1))])
    session.commit()
    assert _detail(client, task)["reading_assist_available"] is True
    response = _assist(client, task)
    assert response.status_code == 200 and "provider terms" not in response.text
    assert upstream.call_args.kwargs["json"] == {"rule": RULE, "text": ANSWER["text"]}


@pytest.mark.parametrize("change", ["expired", "revoked"])
def test_source_rechecked_after_inference(session, client, task, upstream, monkeypatch, change):
    monkeypatch.setattr(reading_assistance, "utc_now", lambda: NOW)
    deadline = NOW + timedelta(seconds=5)
    source = _source(task, contract_expires_at=deadline)
    session.add(source)
    session.commit()
    assert _detail(client, task)["reading_assist_available"] is True

    def changed(*args, **kwargs):
        if change == "expired":
            monkeypatch.setattr(reading_assistance, "utc_now", lambda: deadline)
        else:
            source.allow_ai_processing = False
            session.commit()
        return upstream.return_value

    upstream.side_effect = changed
    assert _assist(client, task).status_code == 403
    upstream.assert_called_once()
    assert _detail(client, task)["reading_assist_available"] is False
