"""Teacher-only E4 assistance is transient and cannot mutate grading state."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import func, select

from edu_grader.contextual_reading import JointEvidence
from edu_grader.reading_assistance import AssistanceRequest
from edu_grader.semantic_review import Findings, content_for, reconcile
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
    VersionStatus,
)
from edu_grader_api.services import reading_assistance
from edu_grader_api.services.assignments import get_student_assignment, save_answer, submit_attempt
from edu_grader_api.services.grader import reading_assistance_payload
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
PROMPT = "   What did each child pack?  "
RED = 'At 9 a.m. Mia packed a "RED  umbrella" because it was raining.'
BLUE = "Mr. Noah packed a blue umbrella."
MATERIAL = f"   \U0001f327  {RED}\r\n{BLUE}   "
SCHEMA = "reading-evidence-v2"
PAYLOAD = {
    "schema_version": SCHEMA,
    "rule": RULE,
    "text": ANSWER["text"],
    "prompt": PROMPT,
    "reading_material": MATERIAL,
}
EMPTY_CONTEXT = {
    "focus": "detail",
    "source": None,
    "anchor": None,
    "subject": None,
    "action": None,
    "object": None,
    "time": None,
    "condition": None,
    "cause": None,
}
RED_TEXT = EMPTY_CONTEXT | {
    "source": RED,
    "anchor": "RED  umbrella",
    "subject": "Mia",
    "action": "packed",
    "object": 'a "RED  umbrella"',
    "time": "At 9 a.m.",
    "cause": "because it was raining",
}
BLUE_TEXT = EMPTY_CONTEXT | {
    "source": BLUE,
    "anchor": "blue umbrella",
    "subject": "Mr. Noah",
    "action": "packed",
    "object": "a blue umbrella",
}


def _span(value, start=0):
    position = MATERIAL.index(value, start)
    return {"start": position, "end": position + len(value)}


def _offsets(context):
    start = MATERIAL.index(context["source"])
    return {
        key: (_span(value, start) if value and key != "focus" else value)
        for key, value in context.items()
    }


MATCH = {"code": "p1", "reason": "supported_entailment", "risks": [], "context": _offsets(RED_TEXT)}
CHECK = {"code": "p2", "reason": "needs_check", "risks": ["entity"], "context": _offsets(BLUE_TEXT)}
EVIDENCE = {
    "schema_version": SCHEMA,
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
    version.prompt = PROMPT
    version.reading_material = MATERIAL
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
    assert before["prompt"] == PROMPT and before["reading_material"] == MATERIAL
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
            MATCH | {"subject": "Mia", "evidence": "red umbrella", "context": RED_TEXT},
            CHECK | {"subject": "Noah", "evidence": "blue umbrella", "context": BLUE_TEXT},
        ],
    }
    upstream.assert_called_once_with(
        f"{settings.grader_base_url.rstrip('/')}/v1/assist/reading",
        json=PAYLOAD,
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
        json=EVIDENCE | {"points": [MATCH, CHECK | {"reason": "phrase", "risks": []}]},
        request=httpx.Request("POST", "http://localhost/"),
    )
    before = _detail(client, task)
    response = _assist(client, task)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "task_id",
        "version",
        "model",
        "requires_review",
        "points",
        "schema_version",
    }
    assert data["requires_review"] is True
    assert len(data["points"]) == 2
    for point in data["points"]:
        assert set(point) == {"code", "reason", "risks", "subject", "evidence", "context"}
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


@pytest.mark.parametrize("case", ["legacy", "closed", "superseded", "other_type", "draft"])
def test_only_current_open_e4_v3_tasks_are_eligible(client, session, task, upstream, case):
    if case == "legacy":
        task.grading_run.policy_version = "2"
    elif case == "closed":
        task.status = ReviewTaskStatus.RESOLVED
    elif case == "draft":
        task.grading_run.question_version.status = VersionStatus.DRAFT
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
    [
        {},
        {"version": True},
        {"version": "0"},
        {"version": 0, "text": "changed"},
        {"version": 0, "prompt": "changed"},
        {"version": 0, "reading_material": "changed"},
        {"version": -1},
    ],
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
        {"schema_version": "reading-evidence-v1"},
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
        {"points": [MATCH | {"context": EMPTY_CONTEXT}, CHECK]},
        {"points": [MATCH, CHECK | {"risks": ["source"]}]},
        {"points": [MATCH, CHECK | {"context": EMPTY_CONTEXT}]},
        {
            "points": [
                MATCH,
                CHECK
                | {"risks": ["source"], "context": EMPTY_CONTEXT | {"time": _span("At 9 a.m.")}},
            ]
        },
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


@pytest.mark.parametrize("change", ["version", "consent", "material", "prompt", "rule", "answer"])
def test_revoke_stale_evidence_after_inference(client, session, task, upstream, change):
    def changed(*args, **kwargs):
        assert not session.in_transaction()
        if change == "version":
            task.version += 1
        elif change == "material":
            task.grading_run.question_version.reading_material = "Changed material."
        elif change == "prompt":
            task.grading_run.question_version.prompt = "Changed question?"
        elif change == "rule":
            task.grading_run.rule_snapshot_json = {}
        elif change == "answer":
            task.grading_run.answer_snapshot_json = {}
        else:
            session.delete(
                session.get(StudentGuardianConsent, task.attempt_answer.attempt.student_id)
            )
        session.commit()
        return upstream.return_value

    upstream.side_effect = changed
    assert _assist(client, task).status_code == (403 if change == "consent" else 409)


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
    assert upstream.call_args.kwargs["json"] == PAYLOAD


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


@pytest.mark.parametrize(
    "field,value",
    [
        ("prompt", "  \t"),
        ("prompt", "Q" * 10001),
        ("prompt", "Student id: A28234"),
        ("reading_material", None),
        ("reading_material", "\n"),
        ("reading_material", "x" * 20001),
        ("reading_material", "Contact Jane at jane@example.org."),
    ],
)
def test_unusable_version_text_is_not_sent_or_advertised(
    client, session, task, upstream, field, value
):
    setattr(task.grading_run.question_version, field, value)
    session.commit()
    assert _detail(client, task)["reading_assist_available"] is False
    response = _assist(client, task)
    assert response.status_code == 503
    assert response.json() == {"detail": "reading assistance unavailable"}
    upstream.assert_not_called()


def test_maximum_length_input_preserves_whitespace_and_unicode():
    answer = ANSWER | {"text": "  \U0001f327".ljust(4000)}
    prompt, material = PROMPT.ljust(10000), MATERIAL.ljust(20000)
    assert reading_assistance_payload(RULE, answer, prompt, material) == PAYLOAD | {
        "prompt": prompt,
        "reading_material": material,
        "text": answer["text"],
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"focus": "unsupported"},
        {"source": None},
        {"source": {"start": False, "end": 10}},
        {"source": {"start": -1, "end": 10}},
        {"source": {"start": 0, "end": len(MATERIAL) + 1}},
        {"source": _span(RED + "\r\n" + BLUE)},
        {"source": _span(RED[1:])},
        {"anchor": None},
        {"anchor": _span("Mia")},
        {"anchor": _span("blue umbrella")},
        {"anchor": _span("RED  umbrella") | {"confidence": 0.99}},
        {"action": "packed"},
        {"action": _span("packed") | {"start": "7"}},
        {"condition": _span("Mr. Noah")},
        {"cause": _span("packed") | {"start": _span("packed")["end"]}},
        {"object": _span("umbrell")},
        {"time": _span("  ", MATERIAL.index("RED"))},
        {"subject": _span("Mia") | {"start": _span("Mia")["end"] + 1}},
        {"score": 1},
    ],
)
def test_only_proven_source_excerpts_reach_the_teacher(client, task, upstream, changes):
    point = MATCH | {"context": MATCH["context"] | changes}
    upstream.return_value = httpx.Response(
        200,
        json=EVIDENCE | {"points": [point, CHECK]},
        request=httpx.Request("POST", "http://localhost/"),
    )
    response = _assist(client, task)
    assert response.status_code == 503
    assert response.json() == {"detail": "reading assistance unavailable"}


@pytest.mark.parametrize("missing", ["schema_version", "context", "condition"])
def test_processor_must_send_complete_v2_contract(client, task, upstream, missing):
    data = EVIDENCE | {"points": [MATCH | {"context": MATCH["context"].copy()}, CHECK]}
    target = {
        "schema_version": data,
        "context": data["points"][0],
        "condition": data["points"][0]["context"],
    }
    del target[missing][missing]
    upstream.return_value = httpx.Response(
        200, json=data, request=httpx.Request("POST", "http://localhost/")
    )
    assert _assist(client, task).status_code == 503


def test_duplicate_anchor_requires_unlocated_source_and_no_excerpts(
    client, session, task, upstream
):
    task.grading_run.question_version.reading_material = MATERIAL + "Another Red\tUmbrella."
    session.commit()
    assert _assist(client, task).status_code == 503
    unknown = MATCH | {"reason": "needs_check", "risks": ["source"], "context": EMPTY_CONTEXT}
    flagged = CHECK | {"risks": ["role", "context"]}
    upstream.return_value = httpx.Response(
        200,
        json=EVIDENCE | {"points": [unknown, flagged]},
        request=httpx.Request("POST", "http://localhost/"),
    )
    response = _assist(client, task)
    assert response.status_code == 200
    first, second = response.json()["points"]
    assert first["context"] == EMPTY_CONTEXT and first["risks"] == ["source"]
    assert second["context"] == BLUE_TEXT and second["risks"] == ["role", "context"]


@pytest.mark.parametrize(
    "tail",
    [
        ". Another statement.",
        '!" She left.',
        "? Next question.",
        "。 He left.",
        "？ She left.",
        "！ He left.",
        " " + "x" * 2000,
    ],
)
def test_context_cannot_quote_multiple_sentences_or_excessive_text(tail):
    material = "red umbrella" + tail
    context = EMPTY_CONTEXT | {
        "source": {"start": 0, "end": len(material)},
        "anchor": {"start": 0, "end": len("red umbrella")},
    }
    point = reading_assistance._ProcessorPoint.model_validate(MATCH | {"context": context})
    with pytest.raises(ValueError):
        point.excerpts(material, "red umbrella")


# Only offsets cross the processor boundary. This example intentionally sends
# the points out of order, and cites both sentences for the second point.
ALIGNED = {
    "actor": "aligned",
    "action": "aligned",
    "object": "aligned",
    "relation": "irrelevant",
    "quantity": "irrelevant",
}
FIRST = "Mia packed a crimson parasol."
SECOND = "Noah packed a green umbrella."
SUPPORTED = MATCH | {
    "reason": "semantic_support",
    "semantic": {
        "status": "supported",
        "checks": ALIGNED,
        "source_quotes": [_span(RED)],
        "answer_quote": {"start": 0, "end": len(FIRST)},
        "previous_risks": ["entity", "insufficient"],
    },
}
CONTRADICTED = CHECK | {
    "risks": ["entity", "context"],
    "semantic": {
        "status": "contradicted",
        "checks": ALIGNED | {"object": "conflict"},
        "source_quotes": [_span(RED), _span(BLUE)],
        "answer_quote": {"start": len(FIRST) + 1, "end": len(ANSWER["text"])},
        "previous_risks": ["entity"],
    },
}
INSUFFICIENT = CHECK | {
    "risks": ["entity", "insufficient"],
    "semantic": {
        "status": "insufficient",
        "checks": ALIGNED | {"object": "unknown"},
        "source_quotes": [],
        "answer_quote": None,
        "previous_risks": ["entity"],
    },
}
V3 = EVIDENCE | {
    "schema_version": "reading-evidence-v3",
    "points": [CONTRADICTED, SUPPORTED],
}


def _v3_result(data, *, material=MATERIAL, answer=ANSWER):
    grader = Mock()
    grader.reading_assistance.return_value = data
    return reading_assistance.reading_assistance(
        grader,
        task_id="task",
        version=1,
        rule=RULE,
        answer=answer,
        prompt=PROMPT,
        reading_material=material,
    )


def test_core_validates_the_actual_grader_reconciliation_contract():
    request = AssistanceRequest.model_validate(PAYLOAD)
    flagged = MATCH | {"reason": "needs_check", "risks": ["insufficient"]}
    baseline = JointEvidence.model_validate(EVIDENCE | {"points": [flagged, CHECK]})
    payload = json.loads(content_for(request, baseline))
    first, second = [p["anchor_line"] for p in payload["points"]]
    findings = Findings.model_validate(
        {
            "points": [
                {"point": 1, "source_ids": [first], "checks": ALIGNED},
                {
                    "point": 2,
                    "source_ids": [second, first],
                    "checks": ALIGNED | {"object": "conflict"},
                },
            ]
        }
    )
    result = reconcile(request, baseline, findings)
    first_point, second_point = _v3_result(result.model_dump(mode="json")).points
    assert first_point.semantic.previous_risks == ["insufficient"] and first_point.risks == []
    assert second_point.semantic.status == "contradicted" and "context" in second_point.risks
    assert first_point.semantic.answer_quote == FIRST.removesuffix(".")
    assert second_point.semantic.answer_quote == SECOND.removesuffix(".")
    assert len(second_point.semantic.source_quotes) == 2
    assert all(q in MATERIAL for q in second_point.semantic.source_quotes)
    assert "blue umbrella" in second_point.semantic.source_quotes[1]


def test_v3_reconstructs_both_sides_from_snapshots_and_preserves_teacher_decision(
    client, session, task, upstream
):
    task.attempt_answer.answer_json = ANSWER | {"text": "Later edit"}
    session.commit()
    before = _detail(client, task)
    upstream.return_value = httpx.Response(200, request=upstream.return_value.request, json=V3)
    response = _assist(client, task)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert upstream.call_args.kwargs["json"] == PAYLOAD
    assert response.json() == V3 | {
        "task_id": str(task.id),
        "version": 0,
        "points": [
            SUPPORTED
            | {
                "subject": "Mia",
                "evidence": "red umbrella",
                "context": RED_TEXT,
                "semantic": SUPPORTED["semantic"]
                | {
                    "source_quotes": [RED],
                    "answer_quote": FIRST,
                },
            },
            CONTRADICTED
            | {
                "subject": "Noah",
                "evidence": "blue umbrella",
                "context": BLUE_TEXT,
                "semantic": CONTRADICTED["semantic"]
                | {
                    "source_quotes": [RED, BLUE],
                    "answer_quote": SECOND,
                },
            },
        ],
    }
    assert _detail(client, task) == before
    assert session.scalar(select(ReviewDecision)) is None


def test_v3_can_retain_risks_on_supported_and_abstain_without_quotations(client, task, upstream):
    partial = SUPPORTED | {"reason": "needs_check", "risks": ["entity"]}
    upstream.return_value = httpx.Response(
        200, request=upstream.return_value.request, json=V3 | {"points": [partial, INSUFFICIENT]}
    )
    result = _assist(client, task)
    assert result.status_code == 200
    first, second = result.json()["points"]
    assert first["risks"] == ["entity"] and first["semantic"]["status"] == "supported"
    assert second["semantic"] == INSUFFICIENT["semantic"]
    assert second["risks"] == ["entity", "insufficient"]


def test_v3_off_contract_responses_are_not_disclosed(client, task, upstream):
    point = SUPPORTED | {"semantic": SUPPORTED["semantic"] | {"answer_quote": "private value"}}
    upstream.return_value = httpx.Response(
        200, request=upstream.return_value.request, json=V3 | {"points": [point, CONTRADICTED]}
    )
    response = _assist(client, task)
    assert response.status_code == 503
    assert response.json() == {"detail": "reading assistance unavailable"}
    assert _detail(client, task)["status"] == "open"


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": SCHEMA},
        {"requires_review": False},
        {"confidence": 0.999},
        {"points": [MATCH, CONTRADICTED]},
        {"points": [SUPPORTED, SUPPORTED]},
        {"points": [SUPPORTED | {"reason": "phrase"}, CONTRADICTED]},
        {"points": [SUPPORTED | {"reason": "needs_check"}, CONTRADICTED]},
        {"points": [SUPPORTED | {"reason": "needs_check", "risks": ["negation"]}, CONTRADICTED]},
        {"points": [SUPPORTED, CONTRADICTED | {"risks": ["entity"]}]},
        {"points": [SUPPORTED, CONTRADICTED | {"risks": ["context"]}]},
        {"points": [SUPPORTED, INSUFFICIENT | {"risks": ["entity"]}]},
        {"points": [SUPPORTED, INSUFFICIENT | {"risks": ["insufficient"]}]},
        {"points": [SUPPORTED, INSUFFICIENT | {"reason": "semantic_support", "risks": []}]},
        {
            "points": [
                SUPPORTED,
                CONTRADICTED | {"semantic": CONTRADICTED["semantic"] | {"checks": ALIGNED}},
            ]
        },
    ],
)
def test_v3_rejects_version_or_risk_inconsistencies(changes):
    with pytest.raises(ValueError):
        _v3_result(V3 | changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"score": 1},
        {"confidence": 0.97},
        {"status": "correct"},
        {"checks": dict.fromkeys(ALIGNED, "irrelevant")},
        {"checks": ALIGNED | {"object": "unknown"}},
        {"checks": ALIGNED | {"actor": "conflict"}},
        {"checks": ALIGNED | {"confidence": 1}},
        {"checks": ALIGNED | {"relation": "true"}},
        {"checks": {key: v for key, v in ALIGNED.items() if key != "relation"}},
        {"previous_risks": ["source"]},
        {"previous_risks": ["role", "role"]},
        {"previous_risks": ["custom"]},
        {"source_quotes": []},
        {"source_quotes": [RED]},
        {"source_quotes": [_span(BLUE)]},
        {"source_quotes": [_span("RED"), _span("umbrella")]},
        {"source_quotes": [_span(RED), _span("packed")]},
        {"source_quotes": [_span(BLUE), _span(RED)]},
        {"source_quotes": [_span(RED), _span(RED)]},
        {"source_quotes": [_span("Mia"), _span("packed"), _span("RED  umbrella"), _span(BLUE)]},
        {"source_quotes": [_span(RED), {"start": len(MATERIAL), "end": len(MATERIAL) + 1}]},
        {"source_quotes": [_span(RED), _span("\r\n")]},
        {"source_quotes": [_span(RED), _span("Noa")]},
        {"source_quotes": [_span(RED) | {"text": "private"}]},
        {"source_quotes": [_span(RED) | {"start": True}]},
        {"answer_quote": None},
        {"answer_quote": FIRST},
        {"answer_quote": {"start": 1, "end": 3}},
        {"answer_quote": {"start": 3, "end": 4}},
        {"answer_quote": {"start": 3, "end": 3}},
        {"answer_quote": {"start": 0, "end": len(ANSWER["text"]) + 1}},
        {"answer_quote": {"start": 0, "end": len(FIRST), "score": 1}},
    ],
)
def test_v3_rejects_forged_or_unbound_evidence(changes):
    point = SUPPORTED | {"semantic": SUPPORTED["semantic"] | changes}
    with pytest.raises(ValueError):
        _v3_result(V3 | {"points": [point, CONTRADICTED]})


def test_v3_can_only_add_a_quantity_conflict_if_all_existing_warnings_remain():
    point = SUPPORTED | {"reason": "needs_check", "risks": ["entity", "insufficient", "quantity"]}
    result = _v3_result(V3 | {"points": [point, CONTRADICTED]})
    assert result.points[0].risks == point["risks"]
    for invalid in (["entity", "quantity"], ["entity", "insufficient", "relation"]):
        with pytest.raises(ValueError):
            _v3_result(V3 | {"points": [point | {"risks": invalid}, CONTRADICTED]})


def test_v3_never_downgrades_risks_for_an_unlocated_anchor():
    point = SUPPORTED | {
        "context": EMPTY_CONTEXT,
        "risks": ["source", "entity"],
        "reason": "needs_check",
        "semantic": SUPPORTED["semantic"] | {"previous_risks": ["source", "entity"]},
    }
    result = _v3_result(V3 | {"points": [point, CONTRADICTED]})
    assert result.points[0].risks == ["source", "entity"]
    for risks in (["source"], ["entity"]):
        with pytest.raises(ValueError):
            _v3_result(V3 | {"points": [point | {"risks": risks}, CONTRADICTED]})


@pytest.mark.parametrize("field", ["answer_quote", "source_quotes"])
def test_v3_bounds_semantic_quotations_by_unicode_code_points(field):
    def run(length):
        text = "\U0001f327" * length
        quote = {"start": 0, "end": length}
        if field == "answer_quote":
            changes = {"answer_quote": quote}
            kwargs = {"answer": ANSWER | {"text": text}}
        else:
            start = len(MATERIAL)
            changes = {"source_quotes": [_span(RED), {"start": start, "end": start + length}]}
            kwargs = {"material": MATERIAL + text}
        point = SUPPORTED | {"semantic": SUPPORTED["semantic"] | changes}
        return _v3_result(V3 | {"points": [point, INSUFFICIENT]}, **kwargs)

    semantic = run(600).points[0].semantic
    quote = semantic.answer_quote if field == "answer_quote" else semantic.source_quotes[-1]
    assert quote == "\U0001f327" * 600
    with pytest.raises(ValueError):
        run(601)
