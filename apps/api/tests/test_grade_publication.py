from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_assignments import authorize, published_assignment_for_student, published_question_version
from test_assignments import client as _assignment_client
from test_assignments import session as _assignment_session
from test_reviews import DeterministicGrader

from edu_grader_api.models import (
    AssignmentItem,
    AssignmentStatus,
    Enrollment,
    ReviewAction,
    ReviewTask,
    Role,
    StudentAttempt,
    Tenant,
    User,
)
from edu_grader_api.services.assignment_results import teacher_assignment_results
from edu_grader_api.services.assignments import get_student_assignment, save_answer, submit_attempt
from edu_grader_api.services.questions import GradeResult
from edu_grader_api.services.reviews import decide_review_task


@pytest.fixture
def database_session() -> Session:
    yield from _assignment_session.__wrapped__()


@pytest.fixture
def api_client(database_session: Session, monkeypatch: pytest.MonkeyPatch):
    yield from _assignment_client.__wrapped__(database_session, monkeypatch)


def test_student_sees_final_score_only_after_teacher_publishes(
    api_client, database_session: Session
) -> None:
    student, _, assignment, item, _ = published_assignment_for_student(database_session)
    _, attempt = get_student_assignment(
        database_session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        assignment_id=assignment.id,
    )
    save_answer(
        database_session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        attempt_id=attempt.id,
        assignment_item_id=item.id,
        answer_json={"format": "text-v1", "text": "5"},
        expected_version=0,
    )
    submit_attempt(
        database_session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        assignment_id=assignment.id,
        idempotency_key=str(uuid4()),
        grader_client=DeterministicGrader(),
    )
    task = database_session.scalar(select(ReviewTask))
    assert task is not None
    database_session.commit()

    before = api_client.get(
        f"/v1/student/assignments/{assignment.id}", headers=authorize(api_client, student)
    )
    confirmed = api_client.post(
        f"/v1/review-tasks/batch-confirm?assignment_id={assignment.id}",
        headers=authorize(api_client, assignment.created_by_user),
        json={"task_ids": [str(task.id)]},
    )
    published = api_client.post(
        f"/v1/assignments/{assignment.id}/attempts/{attempt.id}/publish-results",
        headers=authorize(api_client, assignment.created_by_user),
    )
    after = api_client.get(
        f"/v1/student/assignments/{assignment.id}", headers=authorize(api_client, student)
    )

    assert before.status_code == 200
    assert "grading" not in before.json()
    assert confirmed.status_code == 201
    assert published.status_code == 201
    assert after.json()["grading"] == [
        {"assignment_item_id": str(item.id), "score": 1, "max_score": 1, "feedback": []}
    ]


class MixedGrader:
    def grade(self, question_type, rule_json, answer_json, *, policy_version=None):
        return GradeResult(
            decision="review" if question_type == "M2" else "accepted",
            score=0 if question_type == "M2" else 1,
            grader_version="test",
            evidence={
                "max_score": 2 if question_type == "M2" else 1,
                "requires_review": question_type == "M2",
            },
        )


def _submit(session, student, assignment, grader, *, correction=None):
    _, body = submit_attempt(
        session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        assignment_id=assignment.id,
        attempt_id=correction,
        idempotency_key=str(uuid4()),
        grader_client=grader,
    )
    return session.get(StudentAttempt, UUID(body["attempt_id"]))


def _decide(session, assignment, task, action=ReviewAction.CONFIRM, score=None):
    decide_review_task(
        session,
        tenant_id=assignment.tenant_id,
        teacher_id=assignment.created_by_user_id,
        task_id=task.id,
        action=action,
        version=task.version,
        score=score,
        reason="Check the accepted equivalent form.",
        grader_client=DeterministicGrader(),
    )


def _results(client, assignment):
    response = client.get(
        f"/v1/assignments/{assignment.id}/results",
        headers=authorize(client, assignment.created_by_user),
    )
    assert response.status_code == 200
    assert response.json()["assignment_id"] == str(assignment.id)
    return response.json()


def _publish(client, assignment, attempt):
    return client.post(
        f"/v1/assignments/{assignment.id}/attempts/{attempt.id}/publish-results",
        headers=authorize(client, assignment.created_by_user),
    )


def test_teacher_results_use_current_reviews_and_latest_teacher_scores(
    api_client, database_session: Session
) -> None:
    session = database_session
    student, classroom, assignment, first, version = published_assignment_for_student(session)
    second_version = published_question_version(
        session,
        teacher=assignment.created_by_user,
        tenant=classroom.tenant,
        question_type="M2",
        title="Expressions",
    )
    second = AssignmentItem(assignment=assignment, question_version=second_version, position=2)
    session.add(second)
    others = [
        User(tenant=classroom.tenant, role=Role.STUDENT, school_id=name, display_name=name)
        for name in ("Auto", "Draft", "Absent")
    ]
    session.add_all(Enrollment(classroom=classroom, student=user) for user in others)
    session.flush()
    auto, draft, absent = others
    get_student_assignment(
        session, tenant_id=draft.tenant_id, student_id=draft.id, assignment_id=assignment.id
    )
    mixed = _submit(session, student, assignment, MixedGrader())
    automatic = _submit(session, auto, assignment, DeterministicGrader())
    session.commit()
    initial = _results(api_client, assignment)
    rows = {row["student_id"]: row for row in initial["students"]}
    assert len(rows) == 4
    assert rows[str(student.id)]["status"] == "needs_review"
    assert rows[str(student.id)]["manual_review_count"] == 1
    assert rows[str(student.id)]["auto_confirmation_count"] == 1
    assert rows[str(student.id)]["score"] is None
    assert rows[str(auto.id)]["status"] == "auto_confirmation"
    assert rows[str(auto.id)]["auto_confirmation_count"] == 2
    assert rows[str(auto.id)]["attempt_id"] == str(automatic.id)
    for user in (absent, draft):
        assert rows[str(user.id)]["status"] == "not_submitted"
        assert rows[str(user.id)]["attempt_id"] is None
    assert [item["graded_count"] for item in initial["items"]] == [0, 0]
    review_url = f"/v1/review-tasks?assignment_id={assignment.id}&reason=auto_confirmation"
    queue = api_client.get(review_url, headers=authorize(api_client, assignment.created_by_user))
    assert queue.status_code == 200
    assert sorted(
        (task["student_name"], task["position"]) for task in queue.json()["review_tasks"]
    ) == [("Auto", 1), ("Auto", 2), ("Student", 1)]
    unassigned = session.scalar(select(User).where(User.oidc_subject == "unassigned"))
    assert api_client.get(review_url, headers=authorize(api_client, unassigned)).json() == {
        "review_tasks": []
    }
    assert _publish(api_client, assignment, mixed).status_code == 409

    tasks = {a.assignment_item_id: a.review_tasks[0] for a in mixed.answers}
    _decide(session, assignment, tasks[first.id], ReviewAction.REQUEST_REGRADE)
    _decide(session, assignment, tasks[second.id], ReviewAction.ADJUST_SCORE, 1.5)
    session.commit()
    pending = _results(api_client, assignment)
    row = next(row for row in pending["students"] if row["student_id"] == str(student.id))
    assert row["status"] == "auto_confirmation"
    assert row["auto_confirmation_count"] == 1
    assert row["manual_review_count"] == 0
    assert _publish(api_client, assignment, mixed).status_code == 409

    replacement = session.get(ReviewTask, tasks[first.id].superseded_by_task_id)
    _decide(session, assignment, replacement)
    for answer in automatic.answers:
        _decide(session, assignment, answer.review_tasks[0])
    session.commit()
    assert _publish(api_client, assignment, automatic).status_code == 201
    ready = _results(api_client, assignment)
    rows = {row["student_id"]: row for row in ready["students"]}
    assert rows[str(student.id)]["status"] == "ready_to_publish"
    assert rows[str(student.id)]["score"] == 2.5
    assert rows[str(student.id)]["max_score"] == 3
    assert rows[str(auto.id)]["status"] == "published"
    assert rows[str(auto.id)]["score"] == 2
    assert [item["question_version_id"] for item in ready["items"]] == [
        str(version.id),
        str(second_version.id),
    ]
    assert [item["graded_count"] for item in ready["items"]] == [2, 2]
    assert [item["incorrect_count"] for item in ready["items"]] == [0, 1]
    assert _publish(api_client, assignment, mixed).status_code == 201
    assert _publish(api_client, assignment, mixed).status_code == 409

    session.expire_all()
    session.refresh(assignment)
    queries = []

    def count_query(*args):
        queries.append(args[2])

    event.listen(session.bind, "before_cursor_execute", count_query)
    try:
        teacher_assignment_results(session, assignment)
    finally:
        event.remove(session.bind, "before_cursor_execute", count_query)
    assert len(queries) == 3


def test_results_and_feedback_follow_published_correction(api_client, database_session: Session):
    session = database_session
    student, _, assignment, item, _ = published_assignment_for_student(session)
    teacher = assignment.created_by_user
    original = _submit(session, student, assignment, DeterministicGrader())
    _decide(session, assignment, original.answers[0].review_tasks[0], ReviewAction.ADJUST_SCORE, 0)
    session.commit()
    assert _publish(api_client, assignment, original).status_code == 201
    appeal_url = f"/v1/student/attempts/{original.id}/appeals"
    detail_url = f"/v1/student/assignments/{assignment.id}"
    appeal = api_client.post(
        appeal_url, headers=authorize(api_client, student), json={"reason": "Please check."}
    )
    assert appeal.status_code == 201
    assert _results(api_client, assignment)["students"][0]["has_open_appeal"] is True
    detail = api_client.get(detail_url, headers=authorize(api_client, student)).json()
    assert detail["has_open_appeal"] is True
    approval = api_client.post(
        f"/v1/review-appeals/{appeal.json()['id']}/decisions",
        headers=authorize(api_client, teacher),
        json={"approve": True, "version": 0},
    )
    assert approval.status_code == 201
    correction_id = UUID(approval.json()["correction_attempt_id"])
    assert (
        api_client.post(
            appeal_url, headers=authorize(api_client, student), json={"reason": "Again."}
        ).status_code
        == 409
    )
    pending = _results(api_client, assignment)
    row = pending["students"][0]
    assert row["attempt_id"] == str(original.id)
    assert row["status"] == "published"
    assert row["has_open_appeal"] is False
    assert row["correction_in_progress"] is True
    assert row["score"] == 0
    assert pending["items"][0]["incorrect_count"] == 1
    answer = {"format": "text-v1", "text": "5"}
    save_answer(
        session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        attempt_id=correction_id,
        assignment_item_id=item.id,
        answer_json=answer,
        expected_version=0,
    )
    correction = _submit(
        session, student, assignment, DeterministicGrader(), correction=correction_id
    )
    session.commit()
    corrected = _results(api_client, assignment)
    row = corrected["students"][0]
    assert row["attempt_id"] == str(correction_id)
    assert row["attempt_number"] == 2
    assert row["is_correction"] is True
    assert row["correction_in_progress"] is False
    assert row["status"] == "auto_confirmation"
    assert row["score"] is None
    assert corrected["items"][0]["graded_count"] == 0
    detail = api_client.get(detail_url, headers=authorize(api_client, student)).json()
    assert detail["grading"][0]["score"] == 0
    assert detail["status"] == "correction_pending_review"
    _decide(session, assignment, correction.answers[0].review_tasks[0])
    session.commit()
    assert _publish(api_client, assignment, correction).status_code == 201
    confirmed = _results(api_client, assignment)
    assert confirmed["students"][0]["status"] == "published"
    assert confirmed["students"][0]["score"] == 1
    assert confirmed["items"][0]["graded_count"] == 1
    assert confirmed["items"][0]["incorrect_count"] == 0
    detail = api_client.get(detail_url, headers=authorize(api_client, student)).json()
    assert detail["attempt"]["id"] == str(correction_id)
    assert detail["grading"][0]["score"] == 1
    assert detail["items"][0]["answer"] == answer
    assert detail["status"] == "completed"
    assert detail["has_open_appeal"] is False
    listed = api_client.get("/v1/assignments", headers=authorize(api_client, teacher)).json()
    assert listed["assignments"][0]["submitted_count"] == 1


def test_results_restrict_roster_and_teacher_access(api_client, database_session: Session):
    session = database_session
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    unassigned = session.scalar(select(User).where(User.oidc_subject == "unassigned"))
    foreign = User(
        tenant=Tenant(slug="other", name="Other"),
        role=Role.STUDENT,
        school_id="foreign",
        display_name="Foreign",
    )
    session.add(Enrollment(classroom=classroom, student=foreign))
    session.commit()
    url = f"/v1/assignments/{assignment.id}/results"
    assert api_client.get(url, headers=authorize(api_client, student)).status_code == 404
    assert api_client.get(url, headers=authorize(api_client, unassigned)).status_code == 404
    assert len(_results(api_client, assignment)["students"]) == 1
    teacher = assignment.created_by_user
    assignment.status = AssignmentStatus.VOIDED
    session.commit()
    assert api_client.get(url, headers=authorize(api_client, teacher)).status_code == 404
