from uuid import uuid4

import pytest
from sqlalchemy import func, select
from test_assignments import (
    authorize,
    published_assignment_for_student,
    published_e4_assignment_for_student,
)
from test_assignments import client as _client
from test_assignments import session as _session
from test_grade_publication import _decide, _publish, _submit
from test_reviews import DeterministicGrader

from edu_grader_api.models import (
    AttemptAnswer,
    GradingPolicy,
    GradingRun,
    GradePublication,
    ReviewAction,
    ReviewTask,
    StudentAttempt,
)
from edu_grader_api.services.grader import HttpGraderClient
from edu_grader_api.services.questions import GradeResult


@pytest.fixture
def session():
    yield from _session.__wrapped__()


@pytest.fixture
def client(session, monkeypatch):
    yield from _client.__wrapped__(session, monkeypatch)


def _mistake(session, client, factory=published_assignment_for_student):
    student, _, assignment, item, _ = factory(session)
    attempt = _submit(session, student, assignment, DeterministicGrader())
    _decide(session, assignment, attempt.answers[0].review_tasks[0], ReviewAction.ADJUST_SCORE, 0)
    session.commit()
    assert _publish(client, assignment, attempt).status_code == 201
    return student, assignment, item


def _counts(session):
    return [
        session.scalar(select(func.count()).select_from(model))
        for model in [AttemptAnswer, GradingRun, StudentAttempt, GradePublication, ReviewTask]
    ]


@pytest.mark.parametrize(
    ("text", "score", "decision", "outcome"),
    [
        ("5", 1, "auto_accepted", "correct"),
        ("4", 0, "auto_rejected", "retry"),
        ("late", 1, "needs_review", "review"),
    ],
)
def test_self_check_is_private_and_never_changes_grades(
    session, client, monkeypatch, text, score, decision, outcome
):
    reading = outcome == "review"
    student, assignment, item = _mistake(
        session,
        client,
        published_e4_assignment_for_student if reading else published_assignment_for_student,
    )
    before = _counts(session)
    reqs = []

    def grade(self, kind, rule, answer, *, policy_version=None):
        reqs.append((kind, answer))
        return GradeResult(
            decision=decision,
            score=score,
            grader_version="test",
            evidence={"max_score": 1, "private": "hide", "requires_review": reading},
        )

    monkeypatch.setattr(HttpGraderClient, "grade", grade)
    headers = authorize(client, student)
    url = f"/v1/student/practice/{item.id}/check"
    r = client.post(url, json={"text": text}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "outcome": outcome,
        "score": score,
        "max_score": 1,
        "requires_review": reading,
    }
    assert "no-store" in r.headers["cache-control"]
    assert reqs == [("E4" if reading else "M1", {"format": "text-v1", "text": text})]
    assert _counts(session) == before
    result = client.get(f"/v1/student/assignments/{assignment.id}", headers=headers)
    assert result.json()["grading"][0]["score"] == 0


@pytest.mark.parametrize(
    ("kind", "policy", "supported"),
    [
        ("E1", "1", False),
        ("E1", "2", True),
        ("E4", "1", False),
        ("E4", "2", True),
        ("E4", "3", True),
    ],
)
def test_english_self_check_eligibility_matches_submission(
    session, client, monkeypatch, kind, policy, supported
):
    def english_assignment(session):
        data = published_e4_assignment_for_student(session)
        version = data[-1]
        version.question_type = version.grading_policy.question_type = kind
        version.grading_policy.policy_version = policy
        if kind == "E1":
            version.reading_material = None
            version.rule_json = {"accepted_answers": ["late"]}
        elif policy == "1":
            version.rule_json = {"rubric": "Explain the delay."}
        elif policy == "3":
            point = version.rule_json["scoring_points"][0]
            version.rule_json = {
                "scoring_points": [point | {"subject": "", "alternatives": ["bridge closure"]}],
                "max_score": 1,
            }
        session.commit()
        return data

    student, _, item = _mistake(session, client, english_assignment)
    headers = authorize(client, student)
    listing = client.get("/v1/student/practice", headers=headers)
    assert listing.status_code == 200
    (row,) = listing.json()["items"]
    assert row["item_id"] == str(item.id)
    assert row["target"] is None
    assert row["can_check"] is supported
    calls = []

    def grade(self, question_type, rule, answer, *, policy_version=None):
        calls.append((question_type, policy_version))
        return GradeResult("auto_accepted", 1, {"max_score": 1}, "test")

    monkeypatch.setattr(HttpGraderClient, "grade", grade)
    response = client.post(
        f"/v1/student/practice/{item.id}/check", json={"text": "late"}, headers=headers
    )
    assert response.status_code == (200 if supported else 404)
    assert calls == ([(kind, policy)] if supported else [])


def test_unpublished_unsupported_or_forged_self_checks_never_reach_grader(
    session, client, monkeypatch
):
    student, _, assignment, item, _ = published_assignment_for_student(session)
    reqs = []
    monkeypatch.setattr(HttpGraderClient, "grade", lambda *a, **kw: reqs.append(kw))
    url = f"/v1/student/practice/{item.id}/check"
    for user in (student, assignment.created_by_user):
        headers = authorize(client, user)
        assert client.post(url, json={"text": "5"}, headers=headers).status_code == 404
    headers = authorize(client, student)
    assert (
        client.post(
            f"/v1/student/practice/{uuid4()}/check", json={"text": "5"}, headers=headers
        ).status_code
        == 404
    )
    for bad in ({"text": " "}, {"text": "X" * 501}, {"text": "5", "student_id": str(student.id)}):
        assert client.post(url, json=bad, headers=headers).status_code == 422
    assert not reqs


def test_grader_failure_does_not_return_an_incorrect_mark_or_dependency_details(
    session, client, monkeypatch
):
    student, _, item = _mistake(session, client)

    def fail(*args, **kwargs):
        raise TimeoutError("private downstream detail")

    monkeypatch.setattr(HttpGraderClient, "grade", fail)
    r = client.post(
        f"/v1/student/practice/{item.id}/check",
        json={"text": "5"},
        headers=authorize(client, student),
    )
    assert r.status_code == 503
    assert "private" not in r.text


def test_math_check_requires_supported_policy_and_server_normalized_ast(
    session, client, monkeypatch
):
    student, _, item = _mistake(session, client)
    url = f"/v1/student/practice/{item.id}/check"
    headers = authorize(client, student)
    reqs = []

    def grade(self, kind, rule, answer, *, policy_version=None):
        reqs.append((kind, policy_version, answer))
        return GradeResult(
            decision="partial", score=2, grader_version="test", evidence={"max_score": 3}
        )

    monkeypatch.setattr(HttpGraderClient, "grade", grade)

    def normalize(self, payload):
        assert payload == {"mathjson": ["Add", "x", 1], "variables": ["x"]}
        return {"op": "add"}

    monkeypatch.setattr(HttpGraderClient, "normalize_math_answer", normalize)
    payload = {"format": "mathjson-v1", "latex": "x+1", "mathjson": ["Add", "x", 1]}
    assert client.post(url, json=payload, headers=headers).status_code == 422
    v = item.question_version
    v.question_type = "M2"
    v.rule_json = {"variables": ["x"], "max_score": 3}
    session.commit()
    assert client.post(url, json=payload, headers=headers).status_code == 404
    v.grading_policy = GradingPolicy(question_type="M2", policy_version="2", json_schema={})
    session.commit()
    before = _counts(session)
    for bad in (payload | {"ast": {}}, {"text": "x+1"}, payload | {"latex": " "}):
        assert client.post(url, json=bad, headers=headers).status_code == 422
    r = client.post(url, json=payload, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"outcome": "retry", "score": 2, "max_score": 3, "requires_review": False}
    assert reqs == [("M2", "2", payload | {"ast": {"op": "add"}})]
    assert _counts(session) == before
