from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import append_audit_event
from ..auth import CurrentPrincipal
from ..db import get_session
from ..dependencies import require_role
from ..models import (
    Question,
    QuestionTestCase,
    QuestionTestCaseRun,
    QuestionVersion,
    Role,
    VersionStatus,
)
from ..policies import question_policy_catalog
from ..services.grader import HttpGraderClient
from ..services.questions import (
    QuestionPolicyValidationError,
    QuestionVersionAccessError,
    QuestionVersionStateError,
    create_question,
    create_successor_draft,
    lock_draft_for_edit,
    preview_question_test_answer,
    suggested_question_test_cases,
    publish_question_version,
    run_question_tests,
    update_draft,
)
from ..settings import settings


router = APIRouter(prefix="/v1/questions", tags=["questions"])
version_router = APIRouter(prefix="/v1/question-versions", tags=["questions"])
policy_catalog_router = APIRouter(prefix="/v1/question-policy-catalog", tags=["questions"])


class CreateQuestionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=10_000)
    question_type: str = Field(min_length=1, max_length=20)
    policy_version: str = Field(min_length=1, max_length=20)
    rule: dict[str, object]


class UpdateQuestionVersionRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=10_000)
    rule: dict[str, object] | None = None


class CreateTestCaseRequest(BaseModel):
    category: str = Field(min_length=1, max_length=30)
    answer: dict[str, object]
    expected_decision: str = Field(min_length=1, max_length=30)
    expected_score: float = Field(ge=0)
    expected_evidence: dict[str, object]


class PreviewTestCaseRequest(BaseModel):
    answer: dict[str, object]


@policy_catalog_router.get("")
def question_policy_catalog_route(
    _: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
) -> dict[str, list[dict[str, str]]]:
    return {"policies": question_policy_catalog()}


@router.get("")
def list_question_versions_route(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
    query: str | None = None,
    question_type: str | None = None,
    status: VersionStatus | None = None,
) -> dict[str, list[dict[str, object]]]:
    statement = (
        select(QuestionVersion)
        .join(Question)
        .where(Question.tenant_id == UUID(principal.tenant_id))
    )
    if query:
        statement = statement.where(Question.title.ilike(f"%{query.strip()}%"))
    if question_type:
        statement = statement.where(QuestionVersion.question_type == question_type)
    if status:
        statement = statement.where(QuestionVersion.status == status)
    versions = list(
        session.scalars(
            statement.order_by(Question.title, QuestionVersion.version_number, QuestionVersion.id)
        )
    )
    return {
        "question_versions": [
            {
                "id": str(version.id),
                "question_id": str(version.question_id),
                "title": version.question.title,
                "prompt": version.prompt,
                "question_type": version.question_type,
                "policy_version": version.grading_policy.policy_version,
                "status": version.status.value,
                "max_score": _question_max_score(version.rule_json),
            }
            for version in versions
        ]
    }


def _question_max_score(rule_json: dict[str, object]) -> float | int:
    max_score = rule_json.get("max_score")
    if isinstance(max_score, (int, float)) and not isinstance(max_score, bool) and max_score > 0:
        return max_score
    return 1


@router.post("", status_code=status.HTTP_201_CREATED)
def create_question_route(
    body: CreateQuestionRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str | int]:
    session.rollback()
    try:
        with session.begin():
            version = create_question(
                session,
                tenant_id=UUID(principal.tenant_id),
                actor_user_id=UUID(principal.user_id),
                title=body.title,
                prompt=body.prompt,
                question_type=body.question_type,
                policy_version=body.policy_version,
                rule_json=body.rule,
            )
            session.flush()
    except QuestionPolicyValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"errors": error.errors},
        ) from error

    return {
        "id": str(version.id),
        "title": body.title,
        "version_number": version.version_number,
        "status": version.status.value,
    }


@router.post("/{question_id}/versions", status_code=status.HTTP_201_CREATED)
def create_successor_version_route(
    question_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str | int]:
    try:
        session.rollback()
        with session.begin():
            published_version = session.scalar(
                select(QuestionVersion)
                .join(Question)
                .where(
                    QuestionVersion.question_id == question_id,
                    Question.tenant_id == UUID(principal.tenant_id),
                    QuestionVersion.status == VersionStatus.PUBLISHED,
                )
                .order_by(QuestionVersion.version_number.desc())
                .limit(1)
            )
            if published_version is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
                )
            successor = create_successor_draft(
                session, published_version, actor_user_id=UUID(principal.user_id)
            )
            session.flush()
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None

    return {"id": str(successor.id), "version_number": successor.version_number, "status": "draft"}


@version_router.put("/{version_id}")
def update_question_version_route(
    version_id: UUID,
    body: UpdateQuestionVersionRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            version = _tenant_version(session, version_id, UUID(principal.tenant_id))
            update_draft(
                session,
                version,
                actor_user_id=UUID(principal.user_id),
                prompt=body.prompt,
                rule_json=body.rule,
            )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionPolicyValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"errors": error.errors},
        ) from error
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(version.id), "status": version.status.value}


@version_router.get("/{version_id}/content")
def read_question_content_route(
    version_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    """Return the teacher-safe content snapshot without leaking storage or licenses."""
    version = _tenant_version(session, version_id, UUID(principal.tenant_id))
    return {
        "content_schema_version": version.content_schema_version,
        "content": version.content_json,
        "media": [
            {
                "kind": asset.kind,
                "mime_type": asset.mime_type,
                "byte_size": asset.byte_size,
                "content_hash": asset.content_hash,
                "alt_text": asset.alt_text,
                "position": asset.position,
            }
            for asset in sorted(version.media_assets, key=lambda asset: asset.position)
        ],
        "sources": [
            {
                "provider": source.provider,
                "source_version": source.source_version,
                "content_hash": source.content_hash,
                "license_code": source.license_code,
                "allow_persist": source.allow_persist,
                "allow_student_display": source.allow_student_display,
                "allow_ai_processing": source.allow_ai_processing,
                "allow_redistribution": source.allow_redistribution,
                "contract_expires_at": source.contract_expires_at,
            }
            for source in sorted(
                version.external_content_references,
                key=lambda source: (source.provider, source.source_version, source.created_at),
            )
        ],
    }


@version_router.post("/{version_id}/test-cases", status_code=status.HTTP_201_CREATED)
def create_test_case_route(
    version_id: UUID,
    body: CreateTestCaseRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            version = _tenant_version(session, version_id, UUID(principal.tenant_id))
            lock_draft_for_edit(session, version, actor_user_id=UUID(principal.user_id))
            test_case = QuestionTestCase(
                question_version_id=version.id,
                category=body.category,
                answer_json=body.answer,
                expected_decision=body.expected_decision,
                expected_score=body.expected_score,
                expected_evidence_json=body.expected_evidence,
            )
            session.add(test_case)
            session.flush()
            append_audit_event(
                session,
                tenant_id=UUID(principal.tenant_id),
                actor_user_id=UUID(principal.user_id),
                event_type="question.test_case_created",
                target_type="question_version",
                target_id=version.id,
                metadata={"test_case_id": str(test_case.id)},
            )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(test_case.id), "category": test_case.category}


@version_router.post("/{version_id}/test-case-preview")
def preview_test_case_route(
    version_id: UUID,
    body: PreviewTestCaseRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        version = _tenant_version(session, version_id, UUID(principal.tenant_id))
        result = preview_question_test_answer(
            session,
            version,
            actor_user_id=UUID(principal.user_id),
            answer_json=body.answer,
            grader_client=HttpGraderClient(settings.grader_base_url),
        )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="grader preview failed"
        ) from None
    return {
        "decision": result.decision,
        "score": result.score,
        "evidence": result.evidence,
        "grader_version": result.grader_version,
    }


@version_router.get("/{version_id}/test-case-templates")
def test_case_templates_route(
    version_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict[str, object]]]:
    try:
        version = _tenant_version(session, version_id, UUID(principal.tenant_id))
        templates = suggested_question_test_cases(
            session,
            version,
            actor_user_id=UUID(principal.user_id),
        )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"templates": templates}


@version_router.post("/{version_id}/test-runs", status_code=status.HTTP_201_CREATED)
def run_test_cases_route(
    version_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            version = _tenant_version(session, version_id, UUID(principal.tenant_id))
            run = run_question_tests(
                session,
                version,
                actor_user_id=UUID(principal.user_id),
                trigger="manual",
                grader_client=HttpGraderClient(settings.grader_base_url),
            )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    case_runs = session.execute(
        select(QuestionTestCaseRun, QuestionTestCase.category)
        .join(QuestionTestCase)
        .where(QuestionTestCaseRun.question_test_run_id == run.id)
        .order_by(QuestionTestCase.category, QuestionTestCaseRun.id)
    ).all()
    return {
        "id": str(run.id),
        "status": run.status.value,
        "failure_summary": run.failure_summary,
        "case_runs": [
            {
                "category": category,
                "decision": case_run.decision,
                "score": case_run.score,
                "evidence": case_run.evidence_json,
                "passed": case_run.passed,
                "error_detail": case_run.error_detail,
            }
            for case_run, category in case_runs
        ],
    }


@version_router.post("/{version_id}/publish")
def publish_question_version_route(
    version_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            version = _tenant_version(session, version_id, UUID(principal.tenant_id))
            published = publish_question_version(
                session, version, actor_user_id=UUID(principal.user_id)
            )
    except QuestionVersionAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except QuestionVersionStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(published.id), "status": published.status.value}


def _tenant_version(session: Session, version_id: UUID, tenant_id: UUID) -> QuestionVersion:
    version = session.scalar(
        select(QuestionVersion)
        .join(Question)
        .where(QuestionVersion.id == version_id, Question.tenant_id == tenant_id)
    )
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource not found")
    return version
