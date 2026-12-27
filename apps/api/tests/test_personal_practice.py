"""Real DB coverage for the shared practice list and trial authorization."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from test_ai_question_review import (
    PassingGrader,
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
from edu_grader_api.services import personal_practice, practice_bkt_shadow
from edu_grader_api.services.ai_question_review import accept_review_draft, create_review_revision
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
    version, fresh = _accepted_versions(session, assignment, 2)
    assignment = _assign(session, assignment, version).assignment
    (task,) = _grade(session, student, assignment)
    (initial,) = _practice(session, student)["mastery"]
    assert (initial["attempt_count"], initial["correction_count"]) == (1, 0)
    assert initial["follow_up"]["next_step"] == {
        "version": "practice-next-step-v1",
        "action": "review_feedback",
        "reason": "first_miss",
        "focus": "source",
    }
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
    assert updated["follow_up"]["correction"] == ("full" if full else "miss")
    assert updated["follow_up"]["source"]["assignment_id"] == str(assignment.id)
    assert updated["follow_up"]["new_question"] is None
    assert updated["follow_up"]["retest_in_days"] is None
    step = updated["follow_up"]["next_step"]
    assert step["action"] == ("await_new" if full else "review_feedback")
    assert step["reason"] == ("correction_full" if full else "correction_miss")
    target = _assign(session, assignment, fresh)
    ready = _practice(session, student)["mastery"][0]["follow_up"]
    assert ready["target"]["item_id"] == str(target.id)
    assert ready["next_step"]["action"] == ("try_new" if full else "review_feedback")
    target.assignment.status = AssignmentStatus.VOIDED
    assert _practice(session, student)["mastery"][0]["follow_up"] == updated["follow_up"]
    assert updated["review_in_days"] is None
    (current_event,) = observed[-1]
    assert current_event.event_type == "correction_published"
    assert current_event.score_ratio == int(full)
    assert current_event.event_key != observed[0][0].event_key
    for reviewed in (task, current):
        # A later decision with no corresponding publication cannot support a claim.
        publication = reviewed.attempt_answer.attempt.grade_publication
        decision = reviewed.decisions[0]
        previous = decision.created_at
        decision.created_at = publication.published_at + timedelta(microseconds=1)
        assert "follow_up" not in _practice(session, student)["mastery"][0]
        decision.created_at = previous
        assert "follow_up" in _practice(session, student)["mastery"][0]


def test_follow_up_traces_only_real_misses_through_multiple_whole_assignment_corrections(
    session,
):
    student, _, base, _, _ = published_assignment_for_student(session)
    a, b = _accepted_versions(session, base, 2)
    (right,) = _accepted_versions(session, base, 1, label="Other")
    source = _assign(session, base, a)
    assignment = source.assignment
    session.add(AssignmentItem(assignment=assignment, question_version=right, position=2))
    scope = {"tenant_id": student.tenant_id, "student_id": student.id}
    teacher = {"tenant_id": student.tenant_id, "teacher_id": assignment.created_by_user_id}

    def grade(attempt_id, *, fixed):
        attempt = _submit(
            session, student, assignment, DeterministicGrader(), correction=attempt_id
        )
        original, already_right = current_review_tasks(session, attempt_ids=[attempt.id])
        if fixed:
            _decide(session, assignment, original)
        else:
            _decide(session, assignment, original, ReviewAction.ADJUST_SCORE, 0)
        _decide(session, assignment, already_right)
        publish_attempt_results(
            session, **teacher, assignment_id=assignment.id, attempt_id=attempt.id
        )
        session.flush()
        return attempt

    first = previous = grade(None, fixed=False)
    for fixed in (False, True):
        appeal = create_student_appeal(session, **scope, attempt_id=previous.id, reason="Again")
        link = decide_appeal(
            session,
            **teacher,
            appeal_id=appeal.id,
            approve=True,
            version=appeal.version,
            reason=None,
        )
        assert _practice(session, student) == {"items": [], "mastery": []}
        previous = grade(link.correction_attempt_id, fixed=fixed)
        records = {row["knowledge_point"]: row for row in _practice(session, student)["mastery"]}
        assert "follow_up" not in records["Other"]
        assert records["Addition"]["attempt_count"] == 1
        assert records["Addition"]["follow_up"]["correction"] == ("full" if fixed else "miss")
    next_item = _assign(session, base, b)
    records = _practice(session, student)["mastery"]
    (tracking,) = [row["follow_up"] for row in records if row["knowledge_point"] == "Addition"]
    assert tracking["target"]["item_id"] == str(next_item.id)
    _grade(session, student, next_item.assignment, full=True)
    records = _practice(session, student)["mastery"]
    (result,) = [row["follow_up"] for row in records if "follow_up" in row]
    assert result["correction"] == "full"
    assert result["new_question"]["item_id"] == str(next_item.id)
    assert result["retest_in_days"] == 14
    # An invalid shortcut must not fabricate an improvement or resurrect the original score.
    link.original_attempt_id = first.id
    assert not any("follow_up" in row for row in _practice(session, student)["mastery"])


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


def _accepted_versions(session, assignment, count, *, label="Addition", distinct=False):
    draft, _ = _make_review_draft(session)
    draft.job.tenant_id = assignment.tenant_id
    draft.job.teacher_user_id = assignment.created_by_user_id
    draft.job.curriculum_objective_revision.objective.knowledge_point = label
    draft.job.curriculum_objective_revision.objective.subject = "Mathematics"
    versions = []
    for index in range(count):
        if index:
            draft = _add_second_review_draft(session, draft)
        revision = 1
        if distinct and index >= 2:
            candidate = {
                **draft.candidate_json,
                "prompt": f"What is {index + 2} + 1?",
                "rule_json": {"expected": index + 3, "tolerance": 0},
                "knowledge_point": label,
            }
            revision = create_review_revision(
                session, draft, assignment.created_by_user, 1, candidate, PassingGrader()
            ).revision.revision_number
        _add_validation_run(session, draft, ValidationRunStatus.PASSED)
        accepted = accept_review_draft(session, draft, assignment.created_by_user, revision, False)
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
    (progress,) = _practice(session, student)["mastery"]
    follow_up = progress.pop("follow_up")
    assert follow_up["new_question"]["full_score"] is False
    assert follow_up["correction"] is None and follow_up["retest"] is None
    assert [progress] == [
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


def _dated_grade(session, student, item, opened, *, full, publish=True):
    (task,) = _grade(session, student, item.assignment, full=full, publish=publish)
    attempt = task.attempt_answer.attempt
    attempt.started_at = opened
    attempt.submitted_at = opened + timedelta(minutes=1)
    task.decisions[0].created_at = opened + timedelta(minutes=2)
    if publish:
        attempt.grade_publication.published_at = opened + timedelta(minutes=3)
    session.flush()
    return attempt


def test_offline_shadow_uses_published_fresh_work_without_changing_practice(session, monkeypatch):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, copy = _accepted_versions(session, assignment, 3)
    assert copy.id != b.id and copy.normalized_prompt_hash == b.normalized_prompt_hash
    start = utc_now() - timedelta(days=20)
    for day, version in enumerate((a, b, a, copy)):
        item = _assign(session, assignment, version)
        _dated_grade(session, student, item, start + timedelta(days=day), full=day > 0)
    pending = _assign(session, assignment, a)
    _grade(session, student, pending.assignment, full=True, publish=False)
    session.commit()
    identity = {"tenant_id": student.tenant_id, "student_id": student.id}

    def unavailable():
        raise RuntimeError("Offline only")

    monkeypatch.setattr(practice_bkt_shadow, "_load_predictor", unavailable)
    before = _practice(session, student)
    with pytest.raises(RuntimeError, match="Offline only"):
        practice_bkt_shadow.compare_practice(session, **identity)
    assert _practice(session, student) == before
    calls = []

    def predict(prefix):
        calls.append(prefix)
        return 0.5

    monkeypatch.setattr(practice_bkt_shadow, "_load_predictor", lambda: predict)
    report = practice_bkt_shadow.compare_practice(session, **identity)
    assert calls == [(False,)]
    assert report["next_fresh"]["count"] == report["after_miss"]["full_count"] == 1
    assert _practice(session, student) == before
    assert not (session.new or session.dirty or session.deleted)


def test_real_bkt_compares_published_retest_only_after_feedback(session):
    pytest.importorskip("pyBKT")
    student, _, assignment, _, _ = published_assignment_for_student(session)
    identity = {"tenant_id": student.tenant_id, "student_id": student.id}
    versions = _accepted_versions(session, assignment, 5, distinct=True)
    source, new, early, delayed, next_item = [
        _assign(session, assignment, version) for version in versions
    ]
    start = utc_now() - timedelta(days=20)
    original = _assign(session, assignment, versions[0])
    _dated_grade(session, student, original, start - timedelta(days=1), full=True)
    _dated_grade(session, student, source, start, full=False)
    win = _dated_grade(session, student, new, start + timedelta(days=1), full=True)
    _dated_grade(session, student, early, start + timedelta(days=2), full=True)
    due = win.grade_publication.published_at + timedelta(days=14)
    attempt = _dated_grade(session, student, delayed, due, full=False, publish=False)
    pending = practice_bkt_shadow.compare_practice(session, **identity)
    assert pending["next_fresh"]["count"] == 2
    assert pending["after_miss"]["full_count"] == 1
    assert pending["retest_14d"]["count"] == 0
    publish_attempt_results(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        assignment_id=delayed.assignment_id,
        attempt_id=attempt.id,
    )
    session.commit()
    before = _practice(session, student)
    report = practice_bkt_shadow.compare_practice(session, **identity)
    assert report["engine"] == "pyBKT==1.5.0"
    assert report["next_fresh"]["count"] == 3
    assert report["retest_14d"]["paired_count"] == 1
    assert report["retest_14d"]["full_count"] == 0
    assert report["retest_14d"]["bkt_brier"] == pytest.approx(
        practice_bkt_shadow._load_predictor()((True, True, True)) ** 2
    )
    assert _practice(session, student) == before
    follow_up = before["mastery"][0]["follow_up"]
    assert follow_up["source"]["item_id"] == str(source.id)
    assert follow_up["retest"]["interval_days"] == 14
    assert follow_up["target"]["item_id"] == str(next_item.id)


@pytest.mark.parametrize(
    ("passed", "later_miss"),
    [(True, None), (True, "new_question"), (True, "retest"), (False, None)],
)
def test_follow_up_only_counts_a_separate_new_question_after_fourteen_full_days(
    session, client, monkeypatch, passed, later_miss
):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, c, d, e = _accepted_versions(session, assignment, 5, distinct=True)
    source = _assign(session, assignment, a)
    new = _assign(session, assignment, b)
    early = _assign(session, assignment, c)
    delayed = _assign(session, assignment, d)
    start = utc_now() - timedelta(days=20)
    original = _dated_grade(session, student, source, start, full=False)
    win = _dated_grade(session, student, new, start + timedelta(days=1), full=True)
    due = win.grade_publication.published_at + timedelta(days=14)
    _dated_grade(session, student, early, due - timedelta(seconds=1), full=True)
    monkeypatch.setattr(personal_practice, "utc_now", lambda: due - timedelta(seconds=1))

    def tracking():
        return _practice(session, student)["mastery"][0]["follow_up"]

    before = tracking()
    assert before["version"] == "practice-follow-up-v1"
    assert before["source"]["item_id"] == str(source.id)
    assert before["new_question"]["item_id"] == str(new.id)
    assert before["new_question"]["full_score"] is True
    assert before["retest_in_days"] == 1 and before["target"] is None
    assert before["next_step"]["action"] == "wait_retest"
    assert _list(session, student)[0]["practice_rank"] is None
    monkeypatch.setattr(personal_practice, "utc_now", utc_now)
    ready = tracking()
    assert ready["retest_in_days"] == 0 and ready["retest"] is None
    assert ready["target"]["item_id"] == str(delayed.id)
    assert ready["next_step"]["action"] == "take_retest"
    delayed.assignment.status = AssignmentStatus.VOIDED
    assert tracking()["next_step"]["action"] == "await_retest"
    assert _list(session, student)[0]["practice_rank"] is None
    delayed.assignment.status = AssignmentStatus.PUBLISHED
    attempt = _dated_grade(session, student, delayed, due, full=passed, publish=False)
    pending = tracking()
    assert pending["retest"] is None and pending["target"] is None
    assert pending["next_step"]["action"] == "await_result"
    assert str(attempt.id) not in str(pending) and str(delayed.id) not in str(pending)
    assert _list(session, student)[0]["practice_rank"] is None
    publish_attempt_results(
        session,
        tenant_id=student.tenant_id,
        teacher_id=assignment.created_by_user_id,
        assignment_id=delayed.assignment_id,
        attempt_id=attempt.id,
    )
    next_item = _assign(session, assignment, e)
    session.commit()
    response = client.get("/v1/student/practice", headers=authorize(client, student))
    body = response.json()
    result = body["mastery"][0]["follow_up"]
    assert result["retest"]["interval_days"] == 14
    assert result["retest"]["item_id"] == str(delayed.id)
    assert result["retest"]["full_score"] is passed
    assert result["new_question"]["correction"] is None and result["retest"]["correction"] is None
    assert result["retest_in_days"] is None
    assert not any(str(value) in response.text for value in (attempt.id, win.id, e.id, student.id))
    assert e.prompt not in response.text
    if passed:
        assert result["target"] is None
        assert body["mastery"][0]["review_due"]
        assert result["next_step"]["action"] == "review"
        (history,) = body["items"]
        assert history["item_id"] == str(source.id)
        assert history["practice_rank"] is None and history["practice_reason"] is None
        assert history["target"]["item_id"] == str(next_item.id)
        assert history["target"]["kind"] == "objective" and not history["can_check"]
        # Later whole-assignment corrections must not erase an existing observation.
        teacher = {"tenant_id": student.tenant_id, "teacher_id": assignment.created_by_user_id}
        for prior, field in ((original, None), (win, "new_question"), (attempt, "retest")):
            appeal = create_student_appeal(
                session,
                tenant_id=student.tenant_id,
                student_id=student.id,
                attempt_id=prior.id,
                reason="Please check the assignment again",
            )
            link = decide_appeal(
                session,
                **teacher,
                appeal_id=appeal.id,
                approve=True,
                version=appeal.version,
                reason=None,
            )
            amended = _submit(
                session,
                student,
                prior.assignment,
                DeterministicGrader(),
                correction=link.correction_attempt_id,
            )
            missed = later_miss is not None and field == later_miss
            for task in current_review_tasks(session, attempt_ids=[amended.id]):
                if missed:
                    _decide(session, prior.assignment, task, ReviewAction.ADJUST_SCORE, 0)
                else:
                    _decide(session, prior.assignment, task)
            publish_attempt_results(
                session, **teacher, assignment_id=prior.assignment_id, attempt_id=amended.id
            )
            session.flush()
            if field:
                result[field]["correction"] = "miss" if missed else "full"
            else:
                result["correction"] = "full"
            # A recent correction changes v3's review clock, not the first-attempt history.
            if missed:
                result["next_step"].update(
                    action="review_feedback", reason="correction_miss", focus=field
                )
            elif result["next_step"]["reason"] != "correction_miss":
                result["next_step"].update(action="reflect", reason="retest_full", focus="retest")
            assert tracking() == result
    else:
        assert body["items"][0]["item_id"] == str(delayed.id)
        assert body["items"][0]["practice_rank"] == 1
        assert result["target"]["item_id"] == str(next_item.id)
        assert result["next_step"]["action"] == "review_feedback"
        assert result["next_step"]["focus"] == "retest"
        _grade(session, student, next_item.assignment, full=True)
        restarted = tracking()
        assert restarted["source"]["item_id"] == str(delayed.id)
        assert restarted["new_question"]["item_id"] == str(next_item.id)
        assert restarted["retest"] is None and restarted["retest_in_days"] == 14
        assert restarted["next_step"]["action"] == "wait_retest"
        assert all(row["practice_rank"] is None for row in _list(session, student))


def test_review_and_retest_use_separate_clocks_without_recommending_superseded_misses(
    session, monkeypatch
):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    versions = _accepted_versions(session, assignment, 4, distinct=True)
    source, missed, fresh, retest = [_assign(session, assignment, version) for version in versions]
    start = utc_now() - timedelta(days=18)
    _dated_grade(session, student, source, start, full=False)
    _dated_grade(session, student, missed, start + timedelta(hours=1), full=False)
    first = _dated_grade(session, student, fresh, start + timedelta(hours=2), full=True)
    published = first.grade_publication.published_at
    monkeypatch.setattr(personal_practice, "utc_now", lambda: published)
    waiting = _practice(session, student)
    assert waiting["mastery"][0]["follow_up"]["next_step"]["action"] == "wait_retest"
    assert len(waiting["items"]) == 2
    assert all(row["practice_rank"] is None for row in waiting["items"])
    monkeypatch.setattr(personal_practice, "utc_now", lambda: published + timedelta(days=1))
    due = _practice(session, student)
    (progress,) = due["mastery"]
    assert progress["review_due"] and progress["follow_up"]["retest_in_days"] == 13
    assert progress["follow_up"]["next_step"]["action"] == "review"
    assert progress["follow_up"]["target"] is None
    assert all(
        row["item_id"] != str(missed.id) or row["practice_rank"] is None for row in due["items"]
    )
    monkeypatch.setattr(personal_practice, "utc_now", lambda: published + timedelta(days=14))
    ready = _practice(session, student)["mastery"][0]["follow_up"]
    assert ready["next_step"]["action"] == "take_retest"
    assert ready["target"]["item_id"] == str(retest.id)


def test_completed_source_stays_in_history_without_consuming_a_practice_slot(
    session, client, monkeypatch
):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, c, d = _accepted_versions(session, assignment, 4, distinct=True)
    source, new, delayed = [_assign(session, assignment, version) for version in (a, b, c)]
    start = utc_now() - timedelta(days=20)
    _dated_grade(session, student, source, start, full=False)
    win = _dated_grade(session, student, new, start + timedelta(days=1), full=True)
    due = win.grade_publication.published_at + timedelta(days=14)
    _dated_grade(session, student, delayed, due, full=True)
    session.commit()
    (closed,) = _list(session, student)
    assert closed["item_id"] == str(source.id)
    assert closed["practice_rank"] is None and closed["practice_reason"] is None
    assert closed["can_check"] and closed["target"] is None

    def grade(*args, **kwargs):
        return GradeResult("auto_accepted", 1, {"max_score": 1}, "test")

    monkeypatch.setattr(HttpGraderClient, "grade", grade)
    response = client.post(
        f"/v1/student/practice/{source.id}/check",
        json={"text": "4"},
        headers=authorize(client, student),
    )
    assert response.status_code == 200 and response.json()["outcome"] == "correct"
    (other_version,) = _accepted_versions(session, assignment, 1, label="Other")
    unrelated = _assign(session, assignment, other_version)
    _grade(session, student, unrelated.assignment)
    later = _assign(session, assignment, d)
    _grade(session, student, later.assignment)
    by_id = {row["item_id"]: row for row in _list(session, student)}
    assert by_id[str(source.id)]["practice_rank"] is None
    assert {by_id[str(item.id)]["practice_rank"] for item in (unrelated, later)} == {1, 2}
    # Reusing the original version for a later assignment produces a new mistake.
    repeat = _assign(session, assignment, a)
    _grade(session, student, repeat.assignment)
    by_id = {row["item_id"]: row for row in _list(session, student)}
    assert by_id[str(repeat.id)]["practice_rank"] in (1, 2, 3)
    assert by_id[str(repeat.id)]["practice_reason"] is not None


@pytest.mark.parametrize("duplicate", ["prompt", "question"])
def test_follow_up_never_offers_duplicate_items_in_an_unopened_assignment(session, duplicate):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, copy = _accepted_versions(session, assignment, 3, distinct=duplicate == "question")
    if duplicate == "question":
        copy.question = b.question
        copy.version_number = b.version_number + 1
        assert b.normalized_prompt_hash != copy.normalized_prompt_hash
    else:
        assert (
            b.question_id != copy.question_id
            and b.normalized_prompt_hash == copy.normalized_prompt_hash
        )
    _grade(session, student, _assign(session, assignment, a).assignment)
    pending = _assign(session, assignment, b)
    session.add(AssignmentItem(assignment=pending.assignment, question_version=copy, position=2))
    assert _practice(session, student)["mastery"][0]["follow_up"]["target"] is None
    _grade(session, student, pending.assignment, full=True)
    assert _practice(session, student)["mastery"][0]["follow_up"]["new_question"] is None


def test_follow_up_rejects_repeats_copies_preopened_work_and_other_scopes(session):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    a, b, copy = _accepted_versions(session, assignment, 3)
    assert copy.id != b.id and copy.normalized_prompt_hash == b.normalized_prompt_hash
    start = utc_now() - timedelta(days=3)
    source = _assign(session, assignment, a)
    _dated_grade(session, student, source, start, full=False)
    opened = _assign(session, assignment, b)
    old = _dated_grade(session, student, opened, start + timedelta(hours=1), full=True)
    old.started_at = start + timedelta(minutes=2)
    _grade(session, student, _assign(session, assignment, a).assignment, full=True)
    _grade(session, student, _assign(session, assignment, copy).assignment, full=True)
    unrelated = _accepted_versions(session, assignment, 3, distinct=True)[-1]
    _grade(session, student, _assign(session, assignment, unrelated).assignment, full=True)
    other = Classroom(tenant=classroom.tenant, code="8B", name=classroom.name)
    session.add(Enrollment(classroom=other, student=student))
    session.add(ClassTeacher(classroom=other, teacher=assignment.created_by_user))
    cross_class = _assign(session, assignment, b, classroom=other)
    _grade(session, student, cross_class.assignment, full=True)
    _assign(session, assignment, copy)
    records = _practice(session, student)["mastery"]
    assert len(records) == 3
    (tracking,) = [row["follow_up"] for row in records if "follow_up" in row]
    assert tracking["source"]["item_id"] == str(source.id)
    assert tracking["new_question"] is None and tracking["target"] is None


def test_feedback_does_not_recommend_a_repeat_in_place_of_the_planned_new_item(session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    a, b, c = _accepted_versions(session, assignment, 3, distinct=True)
    original = _assign(session, assignment, a)
    missed = _assign(session, assignment, b)
    _grade(session, student, original.assignment)
    _grade(session, student, missed.assignment)
    repeat = _assign(session, assignment, b)
    fresh = _assign(session, assignment, c)
    practice = _practice(session, student)
    plan = practice["mastery"][0]["follow_up"]
    assert plan["next_step"]["action"] == "review_feedback"
    assert plan["next_step"]["focus"] == "new_question"
    assert plan["target"]["item_id"] == str(fresh.id)
    rows = {row["item_id"]: row for row in practice["items"]}
    focused = rows[str(missed.id)]
    assert focused["target"]["item_id"] == str(repeat.id)
    assert not focused["can_check"] and focused["practice_rank"] is None
    assert focused["practice_reason"] is None
    recommended = rows[str(original.id)]
    assert recommended["target"]["item_id"] == plan["target"]["item_id"]
    assert not recommended["can_check"] and recommended["practice_rank"] == 1


def test_objective_recommendation_prefers_planned_item_over_earlier_copy(session):
    student, _, assignment, _, _ = published_assignment_for_student(session)
    fresh, original, copy = _accepted_versions(session, assignment, 3)
    assert original.normalized_prompt_hash == copy.normalized_prompt_hash
    _grade(session, student, _assign(session, assignment, original).assignment)
    earlier = _assign(session, assignment, copy)
    target = _assign(session, assignment, fresh)
    earlier.assignment.due_at = target.assignment.due_at - timedelta(hours=1)
    practice = _practice(session, student)
    (row,) = practice["items"]
    plan = practice["mastery"][0]["follow_up"]
    assert plan["target"]["item_id"] == str(target.id)
    assert row["target"] == plan["target"] | {"kind": "objective"}
    assert not row["can_check"] and row["practice_rank"] == 1
    target.assignment.status = AssignmentStatus.VOIDED
    practice = _practice(session, student)
    assert practice["mastery"][0]["follow_up"]["target"] is None
    (row,) = practice["items"]
    assert row["target"]["item_id"] == str(earlier.id)
    assert not row["can_check"] and row["practice_rank"] is None


def test_follow_up_preference_cannot_take_another_class_target_and_enable_trial(session):
    student, classroom, assignment, _, _ = published_assignment_for_student(session)
    other = Classroom(tenant=classroom.tenant, code="8B", name="Other class")
    session.add(Enrollment(classroom=other, student=student))
    session.add(ClassTeacher(classroom=other, teacher=assignment.created_by_user))
    fresh, original, copy = _accepted_versions(session, assignment, 3)
    first = _assign(session, assignment, original, classroom=other)
    latest = _assign(session, assignment, original)
    start = utc_now() - timedelta(days=2)
    _dated_grade(session, student, first, start, full=False)
    _dated_grade(session, student, latest, start + timedelta(hours=1), full=False)
    earlier = _assign(session, assignment, copy)
    shared = _assign(session, assignment, fresh)
    only = _assign(session, assignment, fresh, classroom=other)
    earlier.assignment.due_at = shared.assignment.due_at - timedelta(hours=1)
    rows = _list(session, student)
    assert [row["item_id"] for row in rows] == [str(latest.id), str(first.id)]
    assert not any(row["can_check"] for row in rows)
    assert [row["target"]["item_id"] for row in rows] == [str(earlier.id), str(only.id)]
    assert [row["practice_rank"] for row in rows] == [None, 1]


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
    monkeypatch.setattr(practice_bkt_shadow, "_load_predictor", blocked)
    report = practice_bkt_shadow.compare_practice(
        session, tenant_id=student.tenant_id, student_id=student.id
    )
    assert report["next_fresh"]["count"] == 0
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
