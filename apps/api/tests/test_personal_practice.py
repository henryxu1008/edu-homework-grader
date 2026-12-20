"""Real DB coverage for the shared practice list and trial authorization."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from test_ai_question_review import (
    _add_second_review_draft,
    _add_validation_run,
    _make_review_draft,
)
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
    ClassTeacher,
    CurriculumRevisionStatus,
    Enrollment,
    GradingPolicy,
    GuardianConsentStatus,
    PrivacyRequest,
    PrivacyRequestStatus,
    PrivacyRequestType,
    ReviewAction,
    ReviewTaskStatus,
    Role,
    StudentGuardianConsent,
    User,
    ValidationRunStatus,
    VersionStatus,
    utc_now,
)
from edu_grader_api.services import personal_practice
from edu_grader_api.services.ai_question_review import accept_review_draft
from edu_grader_api.services.appeals import create_student_appeal, decide_appeal
from edu_grader_api.services.assignment_results import current_review_tasks
from edu_grader_api.services.grader import HttpGraderClient
from edu_grader_api.services.personal_practice import get_practice, get_practice_items
from edu_grader_api.services.practice_mastery import estimate
from edu_grader_api.services.question_verification import VARIANT_CHECK_VERSION
from edu_grader_api.services.questions import GradeResult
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
        "mastery": [],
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
                "knowledge_point": None,
                "review_due": False,
                "practice_rank": 1,
                "practice_reason": "retry",
                "target": None,
            }
        ],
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
def test_correction_draft_blocks_trial_and_latest_published_result_wins(session, full, monkeypatch):
    observed = []
    replay = personal_practice.replay_mastery

    def capture(events, **kwargs):
        observed.append(events)
        return replay(events, **kwargs)

    monkeypatch.setattr(personal_practice, "replay_mastery", capture)
    student, _, assignment, _, _ = published_assignment_for_student(session)
    (version,) = _accepted_versions(session, assignment, 1)
    assignment = _assign(session, assignment, version).assignment
    (task,) = _grade(session, student, assignment)
    (initial,) = _practice(session, student)["mastery"]
    assert (initial["attempt_count"], initial["correction_count"]) == (1, 0)
    assert observed[-1][0].event_type == "grade_published"
    assert observed[-1][0].decision == "adjust_score"
    assert observed[-1][0].score_ratio == 0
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
    assert _practice(session, student) == {"items": [], "mastery": []}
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
    assert _practice(session, student) == {"items": [], "mastery": []}
    publish_attempt_results(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        assignment_id=assignment.id,
        attempt_id=attempt.id,
    )
    assert [row["miss_count"] for row in _list(session, student)] == ([] if full else [1])
    (updated,) = _practice(session, student)["mastery"]
    assert (updated["attempt_count"], updated["correction_count"]) == (1, 1)
    assert updated["review_in_days"] is None
    (current_event,) = observed[-1]
    assert current_event.event_type == "correction_published"
    assert current_event.score_ratio == int(full)
    assert current_event.event_key != observed[0][0].event_key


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
    assert [row["practice_rank"] for row in items] == [1, 2, 3]
    assert [row["practice_reason"] for row in items] == ["repeated", "retry", "retry"]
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
    assert _list(session, student)[0]["target"]["kind"] == "variant"
    draft.job.curriculum_objective_revision.status = CurriculumRevisionStatus.RETIRED
    row = _list(session, student)[0]
    assert row["can_check"] is False
    assert row["practice_rank"] == 1 and row["practice_reason"] == "retry"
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
    assert [row["practice_rank"] for row in rows] == [1, 2, 3] + [None] * 17
    assert len(statements) <= 4
    assert all(
        "answer_json" not in sql and "question_versions.rule_json" not in sql for sql in statements
    )


def _accepted_versions(session, assignment, count, *, label="Addition"):
    draft, _ = _make_review_draft(session)
    draft.job.tenant_id = assignment.tenant_id
    draft.job.teacher_user_id = assignment.created_by_user_id
    draft.job.curriculum_objective_revision.objective.knowledge_point = label
    draft.job.curriculum_objective_revision.objective.subject = "Mathematics"
    versions = []
    for index in range(count):
        if index:
            draft = _add_second_review_draft(session, draft)
        _add_validation_run(session, draft, ValidationRunStatus.PASSED)
        accepted = accept_review_draft(session, draft, assignment.created_by_user, 1, False)
        accepted.question_version.status = VersionStatus.PUBLISHED
        versions.append(accepted.question_version)
    return versions


def _practice(session, student):
    return get_practice(session, tenant_id=student.tenant_id, student_id=student.id)


@pytest.mark.parametrize(
    "scores,level,percent,interval",
    [
        ([0, 0], "insufficient", None, None),
        ([1, 0.5, 0], "weak", 50, 1),
        ([1, 1, 0], "developing", 60, 3),
        ([1, 1, 1], "secure", 80, 7),
    ],
)
def test_mastery_thresholds_and_review_clock(scores, level, percent, interval):
    now = utc_now()
    for days in (interval - 1, interval) if interval else (0, 100):
        when = (now - timedelta(days=days)).replace(tzinfo=None)
        state = estimate([(when, score) for score in scores], now=now, subject="mathematics")
        assert (state.level, state.mastery_percent) == (level, percent)
        assert state.review_due is (days == interval)
        assert state.review_in_days == (interval - days if interval else None)
        assert state.days_since_last == days


def test_mastery_counts_distinct_latest_reviews_even_without_mistakes(client, session):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    a, b, c = _accepted_versions(session, assignment, 3)
    for version in (a, b, a):
        _grade(session, student, _assign(session, assignment, version).assignment)
    assert _practice(session, student)["mastery"] == [
        {
            "class_name": classroom.name,
            "subject": "mathematics",
            "knowledge_point": "Addition",
            "attempt_count": 2,
            "correction_count": 0,
            "model_version": "practice-mastery-v3",
            "evidence_level": "limited",
            "mastery_percent": None,
            "level": "insufficient",
            "review_due": False,
            "review_in_days": None,
            "days_since_last": 0,
        }
    ]
    for version in (a, c):
        _grade(
            session,
            student,
            _assign(session, assignment, version).assignment,
            full=True,
        )
    practice = _practice(session, student)
    assert practice["mastery"][0]["mastery_percent"] == 60
    assert practice["mastery"][0]["attempt_count"] == 3
    assert [item["knowledge_point"] for item in practice["items"]] == ["Addition"]
    _grade(session, student, _assign(session, assignment, b).assignment, full=True)
    session.commit()
    response = client.get("/v1/student/practice", headers=authorize(client, student))
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["mastery"][0]["mastery_percent"] == 80
    assert response.json()["mastery"][0]["level"] == "secure"
    assert response.json()["mastery"][0]["review_in_days"] == 7


def test_objective_target_is_unique_scoped_and_lower_priority_than_repeat(session):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    a, b, c = _accepted_versions(session, assignment, 3)
    (unrelated,) = _accepted_versions(session, assignment, 1)  # same label, different revision
    for version in (a, b):
        _grade(session, student, _assign(session, assignment, version).assignment)
    _assign(session, assignment, unrelated)
    other = Classroom(tenant=classroom.tenant, code="8B", name="Other class")
    session.add(Enrollment(classroom=other, student=student))
    _assign(session, assignment, c, classroom=other)
    assert all(item["target"] is None for item in _list(session, student))
    alternative = _assign(session, assignment, c)
    _assign(session, assignment, c)  # multiple assignments with the same target version
    rows = _list(session, student)
    assert [row["can_check"] for row in rows] == [False, True]
    assert rows[0]["target"] == {
        "kind": "objective",
        "assignment_id": str(alternative.assignment_id),
        "item_id": str(alternative.id),
        "assignment_title": alternative.assignment.title,
        "position": 1,
    }
    _assign(session, assignment, b)
    assert [row["target"]["kind"] for row in _list(session, student)] == [
        "repeat",
        "objective",
    ]


def test_review_due_precedes_frequent_errors_and_other_class_evidence_is_separate(
    session,
):
    student, classroom, assignment, _, manual = published_assignment_for_student(session)
    versions = _accepted_versions(session, assignment, 3)
    for version in versions:
        (task,) = _grade(session, student, _assign(session, assignment, version).assignment)
        task.attempt_answer.attempt.submitted_at = utc_now() - timedelta(days=2)
    _grade(session, student, assignment)
    _grade(session, student, _assign(session, assignment, manual).assignment)
    other = Classroom(tenant=classroom.tenant, code="8B", name="Other class")
    session.add(Enrollment(classroom=other, student=student))
    session.add(ClassTeacher(classroom=other, teacher=assignment.created_by_user))
    other_item = _assign(session, assignment, versions[0], classroom=other)
    _grade(session, student, other_item.assignment, full=True)
    practice = _practice(session, student)
    assert [(m["class_name"], m["level"], m["attempt_count"]) for m in practice["mastery"]] == [
        (classroom.name, "weak", 3),
        (other.name, "insufficient", 1),
    ]
    assert [row["review_due"] for row in practice["items"]] == [True, True, True, False]
    assert [row["practice_rank"] for row in practice["items"]] == [1, 3, None, 2]
    assert [row["practice_reason"] for row in practice["items"]] == [
        "due",
        "due",
        None,
        "repeated",
    ]
    assert practice["items"][-1]["miss_count"] == 2
    assert practice["items"][-1]["knowledge_point"] is None


def test_shortlist_diversifies_by_class_and_revision_without_changing_trial_access(
    session, client, monkeypatch
):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    a, b, c, d = _accepted_versions(session, assignment, 4)
    (e,) = _accepted_versions(session, assignment, 1)  # same label, different revision
    other = Classroom(tenant=classroom.tenant, code="8B", name=classroom.name)
    session.add(Enrollment(classroom=other, student=student))
    session.add(ClassTeacher(classroom=other, teacher=assignment.created_by_user))
    for version, group in [
        (a, classroom),
        (b, classroom),
        (c, classroom),
        (d, other),
        (e, classroom),
    ]:
        item = _assign(session, assignment, version, classroom=group)
        _grade(session, student, item.assignment)
    session.commit()
    headers = authorize(client, student)
    before = client.get("/v1/student/practice", headers=headers).json()
    rows = before["items"]
    assert [r["practice_rank"] for r in rows] == [1, None, None, 2, 3]
    assert [r["practice_reason"] for r in rows] == [
        "weak",
        None,
        None,
        "retry",
        "retry",
    ]

    def grade(*args, **kwargs):
        return GradeResult("auto_accepted", 1, {"max_score": 1}, "test")

    monkeypatch.setattr(HttpGraderClient, "grade", grade)
    for row in (rows[0], rows[1]):
        assert row["can_check"]
        response = client.post(
            f"/v1/student/practice/{row['item_id']}/check",
            json={"text": "4"},
            headers=headers,
        )
        assert response.status_code == 200 and response.json()["outcome"] == "correct"
    assert client.get("/v1/student/practice", headers=headers).json() == before


def test_duplicate_question_across_classes_only_gets_one_practice_slot(session):
    student, classroom, assignment, _, version = published_assignment_for_student(session)
    _grade(session, student, assignment)
    other = Classroom(tenant=classroom.tenant, code="8B", name="Other class")
    session.add(Enrollment(classroom=other, student=student))
    session.add(ClassTeacher(classroom=other, teacher=assignment.created_by_user))
    item = _assign(session, assignment, version, classroom=other)
    _grade(session, student, item.assignment)
    rows = _list(session, student)
    assert [r["practice_rank"] for r in rows] == [1, None]
    assert [r["practice_reason"] for r in rows] == ["retry", None]
    assert all(r["can_check"] for r in rows)


def test_mastery_excludes_unpublished_unavailable_flagged_and_unresolved_grades(
    session,
):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, c, d = _accepted_versions(session, assignment, 4)
    _grade(session, student, _assign(session, assignment, a).assignment, publish=False)
    (unavailable,) = _grade(session, student, _assign(session, assignment, b).assignment)
    unavailable.grading_run.grader_version = "grader-unavailable"
    (flagged,) = _grade(session, student, _assign(session, assignment, c).assignment)
    flagged.decisions[0].action = ReviewAction.REPORT_RULE_PROBLEM
    (unresolved,) = _grade(session, student, _assign(session, assignment, d).assignment)
    unresolved.status = ReviewTaskStatus.OPEN
    session.flush()
    session.expire_all()
    assert _practice(session, student) == {"mastery": [], "items": []}


def test_active_same_revision_target_revokes_cached_self_check(client, session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b = _accepted_versions(session, assignment, 2)
    original = _assign(session, assignment, a)
    _grade(session, student, original.assignment)
    assert _list(session, student)[0]["can_check"]
    alternative = _assign(session, assignment, b)
    session.commit()
    headers = authorize(client, student)
    practice = client.get("/v1/student/practice", headers=headers).json()
    assert practice["items"][0]["target"]["kind"] == "objective"
    assert practice["items"][0]["practice_rank"] == 1
    assert b.prompt not in str(practice)
    for item in (original, alternative):
        response = client.post(
            f"/v1/student/practice/{item.id}/check", json={"text": "4"}, headers=headers
        )
        assert response.status_code == 404
    _grade(session, student, alternative.assignment, publish=False)
    assert _list(session, student)[0]["target"] is None
    repeat = _assign(session, assignment, a)
    _grade(session, student, repeat.assignment, publish=False)
    assert _list(session, student) == []


def test_legacy_read_only_mistake_cannot_displace_actionable_practice(session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    _grade(session, student, assignment)
    version = published_question_version(
        session,
        teacher=assignment.created_by_user,
        tenant=assignment.tenant,
        question_type="M2",
        title="Legacy",
    )
    _grade(session, student, _assign(session, assignment, version).assignment)
    rows = _list(session, student)
    assert [row["can_check"] for row in rows] == [True, False]
    assert [row["practice_rank"] for row in rows] == [1, None]
    assert [row["practice_reason"] for row in rows] == ["retry", None]


@pytest.mark.parametrize("restriction", ["withdrawn", "requested", "legal_hold", "approved"])
def test_restriction_blocks_source_projection_even_when_called_without_router(
    session, client, restriction, monkeypatch
):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    (version,) = _accepted_versions(session, assignment, 1)
    _grade(session, student, _assign(session, assignment, version).assignment)
    assert _practice(session, student)["mastery"]
    if restriction == "withdrawn":
        consent = session.get(StudentGuardianConsent, student.id)
        consent.requires_guardian_consent = True
        consent.status = GuardianConsentStatus.WITHDRAWN
    else:
        session.add(
            PrivacyRequest(
                tenant_id=student.tenant_id,
                student_id=student.id,
                request_type=PrivacyRequestType.ERASURE,
                status=PrivacyRequestStatus(restriction),
                reason="Privacy request",
                requested_by_user_id=student.id,
            )
        )
    session.commit()

    def blocked(*args, **kwargs):
        pytest.fail("Restricted student reached replay")

    monkeypatch.setattr(personal_practice, "replay_mastery", blocked)
    assert _practice(session, student) == {"mastery": [], "items": []}
    assert client.get("/v1/student/practice", headers=authorize(client, student)).status_code == 403


def test_projection_discards_future_publication_and_mismatched_grader_source(session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b = _accepted_versions(session, assignment, 2)
    (future,) = _grade(session, student, _assign(session, assignment, a).assignment)
    (mismatch,) = _grade(session, student, _assign(session, assignment, b).assignment)
    future.attempt_answer.attempt.grade_publication.published_at = utc_now() + timedelta(days=7)
    mismatch.grading_run.question_version_id = a.id
    session.flush()
    session.expire_all()
    assert _practice(session, student) == {"mastery": [], "items": []}


def test_student_receives_summary_only_and_stale_work_has_no_weak_label(client, session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    ids = []
    for version in _accepted_versions(session, assignment, 5):
        (task,) = _grade(session, student, _assign(session, assignment, version).assignment)
        task.attempt_answer.attempt.submitted_at = utc_now() - timedelta(days=90)
        ids.extend([task.decisions[0].id, task.attempt_answer_id, version.id])
    session.commit()
    res = client.get("/v1/student/practice", headers=authorize(client, student))
    assert res.status_code == 200
    body = res.json()
    (state,) = body["mastery"]
    assert state["model_version"] == "practice-mastery-v3"
    assert state["review_in_days"] is None and state["review_due"] is False
    assert all(row["practice_reason"] in (None, "retry") for row in body["items"])
    assert state["attempt_count"] == 5 and state["evidence_level"] == "limited"
    assert state["level"] == "insufficient" and state["mastery_percent"] is None
    assert not any(row["review_due"] for row in body["items"])
    assert not any(str(identity) in res.text for identity in [*ids, student.id, student.tenant_id])
