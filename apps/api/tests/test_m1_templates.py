import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from edu_grader_api.e2e_support import DeterministicE2EGraderClient
from edu_grader_api.models import QuestionTestCase, QuestionTestRun
from edu_grader_api.services.questions import QuestionVersionStateError, _m1_test_templates
from test_assignments import authorize, make_classroom_data
from test_assignments import client as _assignment_client
from test_assignments import session as _assignment_session


@pytest.fixture
def session() -> Session:
    yield from _assignment_session.__wrapped__()


@pytest.fixture
def client(session: Session, monkeypatch: pytest.MonkeyPatch):
    yield from _assignment_client.__wrapped__(session, monkeypatch)


def test_m1_templates_are_author_only_draft_suggestions(client, session: Session):
    teacher, other, _, _, published, draft = make_classroom_data(session)
    draft.rule_json = {"expected": 5}
    session.commit()
    url = f"/v1/question-versions/{draft.id}/test-case-templates"
    response = client.get(url, headers=authorize(client, teacher))
    assert response.status_code == 200
    assert response.json()["templates"] == [
        {"category": "correct", "answer": {"format": "text-v1", "text": "5"}},
        {"category": "incorrect", "answer": {"format": "text-v1", "text": "4"}},
        {"category": "empty", "answer": {"format": "text-v1", "text": ""}},
        {"category": "boundary", "answer": {"format": "text-v1", "text": "5.0"}},
    ]
    assert session.scalar(select(QuestionTestCase)) is None
    assert session.scalar(select(QuestionTestRun)) is None
    assert client.get(url, headers=authorize(client, other)).status_code == 404
    assert (
        client.get(
            f"/v1/question-versions/{published.id}/test-case-templates",
            headers=authorize(client, teacher),
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    ("expected", "tolerance", "boundary"),
    [
        (0, 0, "0.0"),
        (0.1, 0.2, "0.3"),
        (-3.5, 0.125, "-3.375"),
        (1.25, 0, "1.250"),
        (1e30, 0.1, "1000000000000000000000000000000.1"),
        (1e-8, 1e-8, "0.00000002"),
    ],
)
def test_m1_templates_match_the_numeric_grader(expected, tolerance, boundary):
    rule = {"expected": expected, "tolerance": tolerance}
    templates = _m1_test_templates(rule)
    assert templates[-1]["answer"]["text"] == boundary
    grader = DeterministicE2EGraderClient("unused")
    assert {
        entry["category"]: grader.grade("M1", rule, entry["answer"], policy_version="1").decision
        for entry in templates
    } == {
        "correct": "auto_accepted",
        "incorrect": "auto_rejected",
        "empty": "auto_rejected",
        "boundary": "auto_accepted",
    }


@pytest.mark.parametrize(
    "rule",
    [
        {},
        {"expected": "5"},
        {"expected": True},
        {"expected": float("nan")},
        {"expected": float("inf")},
        {"expected": 4, "tolerance": -1},
        {"expected": 4, "tolerance": False},
        {"expected": 4, "tolerance": float("inf")},
        {"expected": 4, "tolerance": float("nan")},
        {"expected": 4, "tolerance": 1e30},
        {"expected": 1e101},
    ],
)
def test_invalid_or_ambiguous_rules_produce_no_templates(rule):
    with pytest.raises(QuestionVersionStateError):
        _m1_test_templates(rule)
