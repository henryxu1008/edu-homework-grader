"""Teacher-only wrong-answer variants on the regular generation routes."""

import json
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from edu_generator.providers import FakeGenerationProvider
from edu_generator.variants import variant_constraint
from sqlalchemy import select

from edu_grader_api.models import (
    AssignmentStatus,
    AttemptStatus,
    ClassTeacher,
    CurriculumActivityType,
    GeneratedQuestionDraft,
    GenerationJob,
    GenerationQuotaReservation,
    GenerationQuotaUsage,
    ReviewAction,
    ReviewTask,
    ReviewTaskStatus,
    Role,
    StudentAttempt,
    User,
)
from edu_grader_api.routers import ai_question_generation as generation_router
from edu_grader_api.services.assignments import get_student_assignment, save_answer
from test_ai_question_generation_api import (
    ISSUER,
    active_math_revision,
    authorize,
    fetch_only_draft,
)
from test_ai_question_generation_api import client as _client
from test_ai_question_generation_api import session as _session
from test_assignments import published_assignment_for_student
from test_grade_publication import _decide, _submit
from test_reviews import DeterministicGrader


JOBS = "/v1/ai-question-generation/jobs"


@pytest.fixture
def session():
    yield from _session.__wrapped__()


@pytest.fixture
def client(session, monkeypatch):
    yield from _client.__wrapped__(session, monkeypatch)


@pytest.fixture
def calls(monkeypatch):
    requests = []
    provider = FakeGenerationProvider(seed=7)
    generate = provider.generate

    def record(request):
        requests.append(request)
        return generate(request)

    monkeypatch.setattr(provider, "generate", record)
    monkeypatch.setattr(generation_router, "_generation_provider", lambda *_: provider)
    return requests


@pytest.fixture
def reviewed_item(session):
    student, _, assignment, item, version = published_assignment_for_student(session)
    student.display_name = "Private learner name"
    revision = active_math_revision()
    revision.objective.subject = "Mathematics"
    session.add(revision)
    _, attempt = get_student_assignment(
        session, tenant_id=student.tenant_id, student_id=student.id, assignment_id=assignment.id
    )
    save_answer(
        session,
        tenant_id=student.tenant_id,
        student_id=student.id,
        attempt_id=attempt.id,
        assignment_item_id=item.id,
        answer_json={"format": "text-v1", "text": "975319753197531"},
        expected_version=0,
    )
    _submit(session, student, assignment, DeterministicGrader())
    task = session.scalar(select(ReviewTask))
    # The teacher overrules the automatic full score. The final decision must win.
    _decide(session, assignment, task, ReviewAction.ADJUST_SCORE, 0)
    session.commit()
    return student, assignment, item, version, revision, task


def _body(assignment, item, revision, question_type="M1"):
    return {
        "curriculum_objective_revision_id": str(revision.id),
        "items": [{"question_type": question_type, "difficulty_band": "standard"}],
        "requested_count": 1,
        "variant_source": {"assignment_id": str(assignment.id), "assignment_item_id": str(item.id)},
    }


def _headers(client, actor, key="variant"):
    return authorize(client, actor) | {"Idempotency-Key": key}


def test_variant_preserves_origin_without_leaking_class_data_or_recharging_replays(
    session, client, reviewed_item, calls
):
    student, assignment, item, version, revision, _ = reviewed_item
    body = _body(assignment, item, revision) | {"teacher_constraint": "Use a new context."}
    headers = _headers(client, assignment.created_by_user)
    created = client.post(JOBS, headers=headers, json=body)
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["status"] == "ready_for_review"
    assert job["variant_source"] == body["variant_source"]
    assert client.post(JOBS, headers=headers, json=body).json() == job
    assert client.get(JOBS, headers=headers).json()["items"] == [job]
    assert client.get(f"{JOBS}/{job['id']}", headers=headers).json() == job
    stored = session.get(GenerationJob, UUID(job["id"]))
    assert stored.distribution_json["variant_source"] == body["variant_source"]
    assert stored.attempts[0].request_summary["variant_schema_version"] == "classroom-variants-v2"
    assert version.prompt not in str(stored.distribution_json)
    assert version.prompt not in str(stored.attempts[0].request_summary)
    assert len(calls) == 1
    assert calls[0].variant
    assert "variant" not in calls[0].model_dump()
    assert calls[0].avoid_prompts == [version.prompt]
    assert calls[0].teacher_constraint == variant_constraint("M1", body["teacher_constraint"])
    payload = calls[0].model_dump_json()
    for value in (
        "variant_source",
        str(assignment.id),
        str(item.id),
        str(student.id),
        student.display_name,
        "975319753197531",
        assignment.title,
        "incorrect_count",
        "graded_count",
        "class_id",
    ):
        assert value not in payload
    altered = body | {
        "variant_source": body["variant_source"] | {"assignment_item_id": str(uuid4())}
    }
    assert client.post(JOBS, headers=headers, json=altered).status_code == 409
    assert (
        client.post(JOBS, headers=headers, json=body | {"variant_source": None}).status_code == 409
    )
    assert session.scalar(select(GenerationQuotaUsage.used_count)) == 1
    draft = fetch_only_draft(client, headers, job["id"])
    assert draft["teacher_state"] == "pending_review"
    assert "accepted_question_version_id" not in draft
    url = f"/v1/ai-generated-questions/{draft['id']}/regenerate"
    headers["Idempotency-Key"] = "regenerate"
    assert client.post(url, headers=headers, json={"variant_source": None}).status_code == 422
    regenerated = client.post(url, headers=headers, json={})
    assert regenerated.status_code == 201
    assert regenerated.json()["variant_source"] == body["variant_source"]
    assert calls[1].avoid_prompts[0] == version.prompt
    assert calls[1].teacher_constraint == variant_constraint("M1", None)
    assert session.scalar(select(GenerationQuotaUsage.used_count)) == 2
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("question_type", "subject", "prompt"),
    [
        ("M2", "mathematics", "Expand 3(x+1)."),
        ("E1", "english", "Give the plural of mouse."),
        ("E4", "english", "What was the speaker trying to explain?"),
    ],
)
def test_variant_keeps_the_source_type_and_excludes_other_material(
    session, client, reviewed_item, calls, question_type, subject, prompt
):
    _, assignment, item, version, revision, _ = reviewed_item
    assignment.subject = subject
    revision.objective.subject = subject.title()
    revision.allowed_question_types = [question_type]
    version.question_type = question_type
    version.prompt = prompt
    if question_type == "E4":
        version.reading_material = "Private passage with private@example.test"
    session.commit()
    body = _body(assignment, item, revision, question_type)
    response = client.post(JOBS, headers=_headers(client, assignment.created_by_user), json=body)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ready_for_review"
    assert calls[0].items[0].question_type == question_type
    assert calls[0].avoid_prompts == [prompt]
    assert calls[0].teacher_constraint == variant_constraint(question_type, None)
    assert "private@example.test" not in calls[0].model_dump_json()


def test_variant_rechecks_latest_submission_and_teacher_access_on_regeneration(
    session, client, reviewed_item, calls
):
    student, assignment, item, _, revision, _ = reviewed_item
    body = _body(assignment, item, revision)
    teacher = assignment.created_by_user
    headers = _headers(client, teacher)
    job = client.post(JOBS, headers=headers, json=body).json()
    draft = fetch_only_draft(client, headers, job["id"])
    url = f"/v1/ai-generated-questions/{draft['id']}/regenerate"
    session.add(
        StudentAttempt(
            tenant_id=teacher.tenant_id,
            assignment_id=assignment.id,
            student_id=student.id,
            attempt_number=2,
            status=AttemptStatus.SUBMITTED,
        )
    )
    session.commit()
    response = client.post(url, headers=_headers(client, teacher, "late"), json={})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "variant_source_not_eligible"
    session.delete(session.get(ClassTeacher, (assignment.class_id, teacher.id)))
    session.commit()
    response = client.post(url, headers=_headers(client, teacher, "revoked"), json={})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "variant_source_not_found"
    assert len(calls) == 1
    assert session.scalar(select(GenerationQuotaUsage.used_count)) == 1


def test_admin_cannot_see_assignment_references_or_generate_as_the_teacher(
    session, client, reviewed_item, calls
):
    _, assignment, item, _, revision, _ = reviewed_item
    admin = User(
        tenant_id=assignment.tenant_id,
        role=Role.ADMIN,
        oidc_issuer=ISSUER,
        oidc_subject="admin",
        display_name="Admin",
        work_email="admin@example.test",
    )
    session.add(admin)
    session.commit()
    body = _body(assignment, item, revision)
    owner_headers = _headers(client, assignment.created_by_user)
    job = client.post(JOBS, headers=owner_headers, json=body).json()
    draft = fetch_only_draft(client, owner_headers, job["id"])
    headers = _headers(client, admin, "admin")
    assert "variant_source" not in client.get(JOBS, headers=headers).json()["items"][0]
    assert "variant_source" not in client.get(f"{JOBS}/{job['id']}", headers=headers).json()
    assert client.post(JOBS, headers=headers, json=body).status_code == 404
    url = f"/v1/ai-generated-questions/{draft['id']}/regenerate"
    assert client.post(url, headers=headers, json={}).status_code == 404
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("scenario", "status", "code"),
    [
        ("unassigned", 404, "variant_source_not_found"),
        ("wrong_item", 404, "variant_source_not_found"),
        ("draft", 404, "variant_source_not_found"),
        ("wrong_tenant", 404, "variant_source_not_found"),
        ("open", 409, "variant_source_not_eligible"),
        ("full_score", 409, "variant_source_not_eligible"),
        ("different_type", 422, "variant_source_incompatible"),
        ("unsupported", 422, "variant_source_incompatible"),
        ("subject", 422, "variant_source_incompatible"),
        ("activity", 422, "variant_source_incompatible"),
        ("guidance", 422, "variant_source_incompatible"),
        ("unsafe", 422, "variant_source_unsafe"),
        ("long", 422, "variant_source_unsafe"),
    ],
)
def test_invalid_variant_neither_calls_provider_nor_consumes_quota(
    client, session, reviewed_item, calls, scenario, status, code
):
    _, assignment, item, version, revision, task = reviewed_item
    actor = assignment.created_by_user
    body = _body(assignment, item, revision)
    if scenario == "unassigned":
        actor = session.scalar(select(User).where(User.oidc_subject == "unassigned"))
    elif scenario == "wrong_item":
        body["variant_source"]["assignment_item_id"] = str(uuid4())
    elif scenario == "draft":
        assignment.status = AssignmentStatus.DRAFT
    elif scenario == "wrong_tenant":
        assignment.tenant_id = uuid4()
    elif scenario == "open":
        task.status = ReviewTaskStatus.OPEN
    elif scenario == "full_score":
        task.decisions[0].final_score = 1
    elif scenario == "different_type":
        revision.allowed_question_types = ["M1", "M2"]
        body["items"][0]["question_type"] = "M2"
    elif scenario == "unsupported":
        assignment.subject = revision.objective.subject = "english"
        revision.allowed_question_types = ["E2"]
        version.question_type = body["items"][0]["question_type"] = "E2"
    elif scenario == "subject":
        revision.objective.subject = "english"
    elif scenario == "activity":
        revision.activity_type = CurriculumActivityType.LEARNING_ACTIVITY
    elif scenario == "guidance":
        body["teacher_constraint"] = "a" * 501
    elif scenario == "unsafe":
        version.prompt = "Contact someone@example.test"
    elif scenario == "long":
        version.prompt = "x" * 1201
    session.commit()
    response = client.post(JOBS, headers=_headers(client, actor), json=body)
    assert response.status_code == status, response.text
    assert response.json() == {"detail": {"code": code}}
    assert not calls
    assert session.scalar(select(GenerationJob)) is None
    assert session.scalar(select(GenerationQuotaReservation)) is None
    assert session.scalar(select(GenerationQuotaUsage)) is None


def test_variant_cannot_store_normalized_copy_of_source(
    client, session, reviewed_item, monkeypatch
):
    _, assignment, item, version, revision, _ = reviewed_item
    version.prompt = "Compute 3 + 8."
    session.commit()
    provider = FakeGenerationProvider(seed=1)
    generate = provider.generate

    def duplicate(request):
        result = generate(request)
        result.candidates[0].prompt = "  COMPUTE   ３ + ８. "
        return result

    monkeypatch.setattr(provider, "generate", duplicate)
    monkeypatch.setattr(generation_router, "_generation_provider", lambda *_: provider)
    response = client.post(
        JOBS,
        headers=_headers(client, assignment.created_by_user),
        json=_body(assignment, item, revision),
    )
    assert response.status_code == 201
    assert response.json()["status"] == "failed"
    assert response.json()["failure_summary"] == ["variant_source_duplicate"]
    assert session.scalar(select(GeneratedQuestionDraft)) is None


def test_ordinary_generation_preserves_legacy_request_digest(client, reviewed_item, session):
    _, assignment, item, _, revision, _ = reviewed_item
    body = _body(assignment, item, revision)
    del body["variant_source"]
    headers = _headers(client, assignment.created_by_user)
    response = client.post(JOBS, headers=headers, json=body)
    assert response.status_code == 201
    assert "variant_source" not in response.json()
    job = session.get(GenerationJob, UUID(response.json()["id"]))
    legacy_body = body | {
        "teacher_constraint": None,
        "items": [body["items"][0] | {"target_difficulty": 0.5}],
    }
    encoded = json.dumps(legacy_body, sort_keys=True, separators=(",", ":")).encode()
    assert job.request_digest == sha256(encoded).hexdigest()
    assert "variant_source" not in job.distribution_json
    replay = client.post(JOBS, headers=headers, json=body | {"variant_source": None})
    assert replay.json() == response.json()
