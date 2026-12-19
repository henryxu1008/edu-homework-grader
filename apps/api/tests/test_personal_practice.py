"""Real DB coverage for the shared practice list and trial authorization."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from test_ai_question_review import _add_validation_run, _make_review_draft
from test_assignments import authorize, published_assignment_for_student, published_question_version
from test_assignments import client as _client
from test_assignments import session as _session
from test_grade_publication import _decide, _submit
from test_reviews import DeterministicGrader

from edu_grader_api.models import (
    Assignment,
    AssignmentItem,
    AssignmentStatus,
    Classroom,
    Enrollment,
    GradingPolicy,
    ReviewAction,
    ReviewTaskStatus,
    Role,
    StudentGuardianConsent,
    User,
    ValidationRunStatus,
    VersionStatus,
    utc_now,
)
from edu_grader_api.services.ai_question_review import accept_review_draft
from edu_grader_api.services.appeals import create_student_appeal, decide_appeal
from edu_grader_api.services.assignment_results import current_review_tasks
from edu_grader_api.services.personal_practice import get_practice_items
from edu_grader_api.services.question_verification import VARIANT_CHECK_VERSION
from edu_grader_api.services.reviews import publish_attempt_results


@pytest.fixture
def session():
    yield from _session.__wrapped__()


@pytest.fixture
def client(session, monkeypatch):
    yield from _client.__wrapped__(session, monkeypatch)


def _list(session, student):
    return get_practice_items(session, tenant_id=student.tenant_id, student_id=student.id)


def _assign(session, assignment, version, *, classroom=None):
    other = Assignment(
        tenant_id=assignment.tenant_id,
        classroom=classroom or assignment.classroom,
        created_by_user=assignment.created_by_user,
        title="Practice",
        subject=assignment.subject,
        due_at=utc_now() + timedelta(days=1),
        submission_rule_json={"allow_late": False},
        status=AssignmentStatus.PUBLISHED,
    )
    item = AssignmentItem(assignment=other, question_version=version, position=1)
    session.add(item)
    session.flush()
    return item


def _grade(session, student, assignment, *, full=False, publish=True):
    attempt = _submit(session, student, assignment, DeterministicGrader())
    tasks = current_review_tasks(session, attempt_ids=[attempt.id])
    for task in tasks:
        if full:
            _decide(session, assignment, task)
        else:
            _decide(session, assignment, task, ReviewAction.ADJUST_SCORE, 0)
    if publish:
        publish_attempt_results(
            session,
            tenant_id=student.tenant_id,
            teacher_id=assignment.created_by_user_id,
            assignment_id=assignment.id,
            attempt_id=attempt.id,
        )
    session.flush()
    return tasks


def test_private_publication_no_grade_or_answer_leak(client, session):
    student, classroom, assignment, item, version = published_assignment_for_student(session)
    other = User(tenant=classroom.tenant, role=Role.STUDENT, school_id="S-2", display_name="Other")
    session.add(Enrollment(classroom=classroom, student=other))
    session.flush()
    _grade(session, other, assignment)
    assert _list(session, student) == []
    (task,) = _grade(session, student, assignment, publish=False)
    assert _list(session, student) == []
    publish_attempt_results(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        assignment_id=assignment.id,
        attempt_id=task.attempt_answer.attempt_id,
    )
    session.commit()
    res = client.get("/v1/student/practice", headers=authorize(client, student))
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.json() == {
        "items": [
            {
                "assignment_id": str(assignment.id),
                "item_id": str(item.id),
                "assignment_title": assignment.title,
                "position": 1,
                "subject": "mathematics",
                "question_type": "M1",
                "prompt": version.prompt,
                "reading_material": None,
                "can_check": True,
                "can_check_math": False,
                "miss_count": 1,
                "target": None,
            }
        ]
    }
    assert (
        client.get(
            "/v1/student/practice", headers=authorize(client, assignment.created_by_user)
        ).status_code
        == 404
    )
    assert get_practice_items(session, tenant_id=uuid4(), student_id=student.id) == []
    task.status = ReviewTaskStatus.OPEN
    assert _list(session, student) == []
    task.status = ReviewTaskStatus.RESOLVED
    session.delete(session.scalar(select(Enrollment).where(Enrollment.student_id == student.id)))
    assert _list(session, student) == []


def test_same_version_across_classes_and_pending_results_cannot_be_tried(session):
    student, classroom, assignment, _, version = published_assignment_for_student(session)
    _grade(session, student, assignment)
    other = Classroom(tenant=classroom.tenant, code="7B", name="Other")
    session.add(other)
    pending = _assign(session, assignment, version, classroom=other)
    assert _list(session, student)[0]["target"] is None
    session.add(Enrollment(classroom=other, student=student))
    assert _list(session, student) == []
    pending.assignment.status = AssignmentStatus.VOIDED
    assert _list(session, student)[0]["target"] is None
    repeat = _assign(session, assignment, version)
    repeat.assignment.due_at = utc_now() - timedelta(days=1)
    assert _list(session, student) == []
    repeat.assignment.submission_rule_json = {"allow_late": True}
    row = _list(session, student)[0]
    assert row["target"]["kind"] == "repeat"
    assert row["can_check"] is False
    _grade(session, student, repeat.assignment, full=True, publish=False)
    assert _list(session, student) == []


@pytest.mark.parametrize("full", [True, False])
def test_correction_draft_blocks_trial_and_latest_published_result_wins(session, full):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    (task,) = _grade(session, student, assignment)
    appeal = create_student_appeal(
        session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        attempt_id=task.attempt_answer.attempt_id,
        reason="Please check again.",
    )
    correction = decide_appeal(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        appeal_id=appeal.id,
        approve=True,
        version=appeal.version,
        reason=None,
    )
    session.flush()
    assert _list(session, student) == []
    attempt = _submit(
        session,
        student,
        assignment,
        DeterministicGrader(),
        correction=correction.correction_attempt_id,
    )
    (current,) = current_review_tasks(session, attempt_ids=[attempt.id])
    if full:
        _decide(session, assignment, current)
    else:
        _decide(session, assignment, current, ReviewAction.ADJUST_SCORE, 0)
    assert _list(session, student) == []
    publish_attempt_results(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        assignment_id=assignment.id,
        attempt_id=attempt.id,
    )
    assert [row["miss_count"] for row in _list(session, student)] == ([] if full else [1])


def test_missing_consent_cannot_read_practice(client, session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    _grade(session, student, assignment)
    session.delete(session.get(StudentGuardianConsent, student.id))
    session.commit()
    response = client.get("/v1/student/practice", headers=authorize(client, student))
    assert response.status_code == 403


def test_repeated_misses_prioritized_then_cleared_on_full_score(session):
    student, classroom, assignment, _, version = published_assignment_for_student(session)
    _grade(session, student, assignment)
    repeat = _assign(session, assignment, version)
    _grade(session, student, repeat.assignment)
    for title in ("Previous", "Newest"):
        other = published_question_version(
            session,
            teacher=assignment.created_by_user,
            tenant=classroom.tenant,
            question_type="M1",
            title=title,
        )
        _grade(session, student, _assign(session, assignment, other).assignment)
    items = _list(session, student)
    assert [row["miss_count"] for row in items] == [2, 1, 1]
    assert items[0]["item_id"] == str(repeat.id)
    assert items[1]["prompt"] == "Prompt for Newest"
    _grade(session, student, _assign(session, assignment, version).assignment, full=True)
    assert len(_list(session, student)) == 2


def test_only_assigned_accepted_direct_variant_precedes_repeat_and_clears_source(session):
    student, _, assignment, original, version = published_assignment_for_student(session)
    _grade(session, student, assignment)
    draft, _ = _make_review_draft(session)
    draft.job.tenant_id = assignment.tenant_id
    draft.job.teacher_user_id = assignment.created_by_user_id
    draft.job.distribution_json = {
        "variant_source": {
            "assignment_id": str(assignment.id),
            "assignment_item_id": str(original.id),
        }
    }
    run = _add_validation_run(session, draft, ValidationRunStatus.PASSED)
    run.feature_summary_json = {"variant_check": VARIANT_CHECK_VERSION}
    accepted = accept_review_draft(session, draft, assignment.created_by_user, 1, False)
    variant = accepted.question_version
    _assign(session, assignment, version)
    followup = _assign(session, assignment, variant)
    assert _list(session, student)[0]["target"]["kind"] == "repeat"
    variant.status = VersionStatus.PUBLISHED
    followup.assignment.status = AssignmentStatus.DRAFT
    assert _list(session, student)[0]["target"]["kind"] == "repeat"
    followup.assignment.status = AssignmentStatus.PUBLISHED
    row = _list(session, student)[0]
    assert row["can_check"] is False
    assert row["target"] == {
        "assignment_id": str(followup.assignment_id),
        "item_id": str(followup.id),
        "assignment_title": followup.assignment.title,
        "position": 1,
        "kind": "variant",
    }
    _grade(session, student, followup.assignment, full=True)
    assert _list(session, student) == []


@pytest.mark.parametrize(
    "question_type,policy,expected", [("M2", "1", False), ("M2", "2", True), ("M1", "2", False)]
)
def test_math_editor_only_for_m2_policy_two(session, question_type, policy, expected):
    student, _, assignment, _, version = published_assignment_for_student(session)
    version.question_type = question_type
    version.grading_policy = GradingPolicy(
        question_type=question_type, policy_version=policy, json_schema={}
    )
    _grade(session, student, assignment)
    row = _list(session, student)[0]
    assert row["can_check_math"] is expected
    assert row["can_check"] is (question_type == "M1" or expected)


def test_bounded_list_uses_bulk_queries_without_answer_content(session):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    for position in range(2, 23):
        version = published_question_version(
            session,
            teacher=assignment.created_by_user,
            tenant=classroom.tenant,
            question_type="M1",
            title=str(position),
        )
        session.add(
            AssignmentItem(assignment=assignment, question_version=version, position=position)
        )
    _grade(session, student, assignment)
    session.expire_all()
    identity = {"tenant_id": student.tenant_id, "student_id": student.id}
    statements = []

    @event.listens_for(session.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, statement, *args):
        statements.append(statement)

    rows = get_practice_items(session, **identity)
    assert [row["position"] for row in rows] == list(range(1, 21))
    assert len(statements) <= 4
    assert all(
        "answer_json" not in sql and "question_versions.rule_json" not in sql for sql in statements
    )
