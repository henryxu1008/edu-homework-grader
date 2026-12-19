from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from edu_grader_api.auth import VerifiedIdentity, get_token_verifier
from edu_grader_api.db import Base, get_session
from edu_grader_api.e2e_support import DeterministicE2EGraderClient
from edu_grader_api.main import app
from edu_grader_api.models import (
    AuditLog,
    ExternalContentReference,
    Question,
    QuestionMediaAsset,
    QuestionTestCase,
    QuestionVersion,
    Role,
    Tenant,
    User,
)
from edu_grader_api.routers import questions as questions_router
from edu_grader_api.services.questions import _unmatched_text
from edu_grader_api.settings import settings


ISSUER = "http://localhost:8080/realms/edu-grader"


def test_english_incorrect_template_uses_terminal_punctuation_normalization() -> None:
    assert (
        _unmatched_text(
            {
                "accepted_answers": ["x."],
                "normalization": {"ignore_terminal_punctuation": True},
            },
            "accepted_answers",
        )
        == "q"
    )


@dataclass
class StaticVerifier:
    identity: VerifiedIdentity

    def verify(self, token: str) -> VerifiedIdentity:
        return self.identity


@pytest.fixture
def session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    yield session
    session.close()


@pytest.fixture
def client(session: Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(settings, "oidc_issuer", ISSUER)
    monkeypatch.setattr(settings, "oidc_tenant_slug", "pilot")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def authorize(client: TestClient, user: User) -> dict[str, str]:
    client.app.dependency_overrides[get_token_verifier] = lambda: StaticVerifier(
        VerifiedIdentity(issuer=ISSUER, subject=user.oidc_subject or "", school_id=user.school_id)
    )
    return {"Authorization": "Bearer test-token"}


def test_teacher_can_create_a_tenant_scoped_question(client: TestClient, session: Session) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()

    response = client.post(
        "/v1/questions",
        headers=authorize(client, teacher),
        json={
            "title": "Addition",
            "prompt": "What is 2 + 3?",
            "question_type": "M1",
            "policy_version": "1",
            "rule": {"expected": 5},
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Addition"
    assert body["version_number"] == 1
    assert body["status"] == "draft"
    assert body["id"]

    version = session.scalar(select(QuestionVersion).where(QuestionVersion.id == UUID(body["id"])))
    assert version is not None
    publish_response = client.post(
        f"/v1/question-versions/{version.id}/publish",
        headers=authorize(client, teacher),
    )
    assert publish_response.status_code == 409


def test_teacher_must_retest_changed_rule_before_publishing(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(questions_router, "HttpGraderClient", DeterministicE2EGraderClient)
    teacher = User(
        tenant=Tenant(slug="pilot", name="Pilot"),
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add(teacher)
    session.commit()
    headers = authorize(client, teacher)
    prompt = "What is 2 + 3?"
    created = client.post(
        "/v1/questions",
        headers=headers,
        json={
            "title": "Addition",
            "prompt": prompt,
            "question_type": "M1",
            "policy_version": "1",
            "rule": {"expected": 5},
        },
    )
    assert created.status_code == 201
    path = f"/v1/question-versions/{created.json()['id']}"
    for category, text in (
        ("correct", "5"),
        ("incorrect", "4"),
        ("empty", ""),
        ("boundary", "5.0"),
    ):
        answer = {"format": "text-v1", "text": text}
        preview = client.post(f"{path}/test-case-preview", headers=headers, json={"answer": answer})
        assert preview.status_code == 200
        expected = preview.json()
        case = client.post(
            f"{path}/test-cases",
            headers=headers,
            json={
                "category": category,
                "answer": answer,
                "expected_decision": expected["decision"],
                "expected_score": expected["score"],
                "expected_evidence": expected["evidence"],
            },
        )
        assert case.status_code == 201

    def run_tests() -> str:
        response = client.post(f"{path}/test-runs", headers=headers)
        assert response.status_code == 201
        return response.json()["status"]

    def change_rule(expected_answer: int) -> None:
        body = {"prompt": prompt, "rule": {"expected": expected_answer}}
        assert client.put(path, headers=headers, json=body).status_code == 200

    assert run_tests() == "passed"
    assert "question.rule_changed" not in session.scalars(select(AuditLog.event_type))
    change_rule(6)
    assert client.post(f"{path}/publish", headers=headers).status_code == 409
    assert run_tests() == "failed"
    change_rule(5)
    assert client.post(f"{path}/publish", headers=headers).status_code == 409
    assert run_tests() == "passed"
    assert client.post(f"{path}/publish", headers=headers).status_code == 200


def test_teacher_can_read_safe_question_content_metadata(
    client: TestClient, session: Session
) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    version = QuestionVersion(
        question=Question(tenant=tenant, created_by_user=teacher, title="Addition"),
        version_number=1,
        status="draft",
        prompt="What is 2 + 3?",
        question_type="M1",
        grading_policy_id=uuid4(),
        rule_json={"expected": 5},
        created_by_user=teacher,
    )
    version.media_assets.append(
        QuestionMediaAsset(
            kind="image",
            storage_key="private/question-assets/example.png",
            mime_type="image/png",
            byte_size=42,
            content_hash="a" * 64,
            alt_text="Worked example",
            position=1,
        )
    )
    version.external_content_references.append(
        ExternalContentReference(
            provider="open-content",
            external_id="private-provider-id",
            source_version="2026-07",
            content_hash="b" * 64,
            license_code="CC-BY-4.0",
            license_snapshot_json={"private": "license terms"},
            tenant_scope=tenant,
            allow_persist=True,
            allow_student_display=True,
            allow_ai_processing=False,
            allow_redistribution=True,
        )
    )
    session.add_all([tenant, teacher, version])
    session.commit()

    response = client.get(
        f"/v1/question-versions/{version.id}/content", headers=authorize(client, teacher)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["content_schema_version"] == "question-content-v1"
    assert body["content"]["stem"] == [{"kind": "text", "text": "What is 2 + 3?"}]
    assert body["media"] == [
        {
            "kind": "image",
            "mime_type": "image/png",
            "byte_size": 42,
            "content_hash": "a" * 64,
            "alt_text": "Worked example",
            "position": 1,
        }
    ]
    assert body["sources"][0]["provider"] == "open-content"
    assert "storage_key" not in body["media"][0]
    assert "external_id" not in body["sources"][0]
    assert "license_snapshot_json" not in body["sources"][0]


def test_teacher_previews_a_draft_test_answer_without_persisting_it(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()
    headers = authorize(client, teacher)
    created = client.post(
        "/v1/questions",
        headers=headers,
        json={
            "title": "Addition",
            "prompt": "What is 2 + 3?",
            "question_type": "M1",
            "policy_version": "1",
            "rule": {"expected": 5},
        },
    )

    class PreviewGrader:
        def __init__(self, _: str) -> None:
            pass

        def grade(self, *_: object, **__: object) -> object:
            from edu_grader_api.services.questions import GradeResult

            return GradeResult(
                decision="auto_accepted",
                score=1,
                evidence={"criterion": "numeric_value"},
                grader_version="preview@1",
            )

    monkeypatch.setattr(questions_router, "HttpGraderClient", PreviewGrader)
    response = client.post(
        f"/v1/question-versions/{created.json()['id']}/test-case-preview",
        headers=headers,
        json={"answer": {"format": "text-v1", "text": "5"}},
    )

    assert response.status_code == 200
    assert response.json() == {
        "decision": "auto_accepted",
        "score": 1,
        "evidence": {"criterion": "numeric_value"},
        "grader_version": "preview@1",
    }
    assert session.scalar(
        select(QuestionVersion).where(QuestionVersion.id == UUID(created.json()["id"]))
    )
    assert (
        session.scalars(
            select(QuestionTestCase).where(
                QuestionTestCase.question_version_id == UUID(created.json()["id"])
            )
        ).all()
        == []
    )


def test_teacher_preview_preserves_not_found_for_an_unknown_version(
    client: TestClient, session: Session
) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()

    response = client.post(
        f"/v1/question-versions/{uuid4()}/test-case-preview",
        headers=authorize(client, teacher),
        json={"answer": {"format": "text-v1", "text": "5"}},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "resource not found"}


def test_teacher_receives_editable_english_test_case_templates(
    client: TestClient, session: Session
) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()
    headers = authorize(client, teacher)
    created = client.post(
        "/v1/questions",
        headers=headers,
        json={
            "title": "Vocabulary",
            "prompt": "Name the animal.",
            "question_type": "E1",
            "policy_version": "2",
            "rule": {
                "accepted_answers": ["cat"],
                "normalization": {
                    "unicode_form": "NFKC",
                    "collapse_whitespace": True,
                    "ignore_case": True,
                    "ignore_terminal_punctuation": True,
                },
                "max_score": 1,
            },
        },
    )

    response = client.get(
        f"/v1/question-versions/{created.json()['id']}/test-case-templates", headers=headers
    )

    assert response.status_code == 200
    assert response.json() == {
        "templates": [
            {"category": "correct", "answer": {"format": "text-v1", "text": "cat"}},
            {"category": "incorrect", "answer": {"format": "text-v1", "text": "x"}},
            {"category": "empty", "answer": {"format": "text-v1", "text": ""}},
            {"category": "boundary", "answer": {"format": "text-v1", "text": " cat. "}},
        ]
    }


def test_teacher_e4_templates_keep_the_incorrect_answer_free_of_evidence_phrase(
    client: TestClient, session: Session
) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()
    headers = authorize(client, teacher)
    created = client.post(
        "/v1/questions",
        headers=headers,
        json={
            "title": "Reading evidence",
            "prompt": "Why was the bridge closed?",
            "question_type": "E4",
            "policy_version": "2",
            "rule": {
                "scoring_points": [
                    {"id": "cause", "evidence_phrases": ["bridge closed"], "score": 1},
                    {"id": "condition", "evidence_phrases": ["road flooded"], "score": 2},
                ],
                "max_score": 3,
            },
        },
    )

    response = client.get(
        f"/v1/question-versions/{created.json()['id']}/test-case-templates", headers=headers
    )

    assert response.status_code == 200
    templates = {
        template["category"]: template["answer"]["text"]
        for template in response.json()["templates"]
    }
    incorrect = templates["incorrect"]
    assert templates["correct"] == "bridge closed\nroad flooded"
    assert templates["needs_review"] == "bridge closed\nroad flooded"
    assert incorrect == "x"
    assert "bridge closed" not in incorrect.casefold()
    assert "road flooded" not in incorrect.casefold()


def test_teacher_lists_and_filters_question_versions(client: TestClient, session: Session) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()
    headers = authorize(client, teacher)
    created = client.post(
        "/v1/questions",
        headers=headers,
        json={
            "title": "Algebra addition",
            "prompt": "What is 2 + 3?",
            "question_type": "M1",
            "policy_version": "1",
            "rule": {"expected": 5},
        },
    )

    response = client.get(
        "/v1/questions?query=algebra&question_type=M1&status=draft", headers=headers
    )

    assert response.status_code == 200
    assert response.json() == {
        "question_versions": [
            {
                "id": created.json()["id"],
                "question_id": response.json()["question_versions"][0]["question_id"],
                "title": "Algebra addition",
                "prompt": "What is 2 + 3?",
                "question_type": "M1",
                "policy_version": "1",
                "status": "draft",
                "max_score": 1,
            }
        ]
    }


def test_teacher_reads_question_policy_catalog(client: TestClient, session: Session) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()

    response = client.get("/v1/question-policy-catalog", headers=authorize(client, teacher))

    assert response.status_code == 200
    assert {"question_type": "E4", "policy_version": "2"} in response.json()["policies"]
    assert {"question_type": "E4", "policy_version": "1"} not in response.json()["policies"]


def test_teacher_cannot_create_a_new_e4_v1_question(client: TestClient, session: Session) -> None:
    tenant = Tenant(slug="pilot", name="Pilot")
    teacher = User(
        tenant=tenant,
        role=Role.TEACHER,
        oidc_issuer=ISSUER,
        oidc_subject="teacher",
        display_name="Teacher",
    )
    session.add_all([tenant, teacher])
    session.commit()

    response = client.post(
        "/v1/questions",
        headers=authorize(client, teacher),
        json={
            "title": "Legacy E4",
            "prompt": "Explain.",
            "question_type": "E4",
            "policy_version": "1",
            "rule": {"rubric": "Legacy rubric"},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == [
        {"path": "/", "message": "policy E4@1 cannot be used for new questions"}
    ]
