from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..auth import CurrentPrincipal
from ..db import get_session
from ..dependencies import require_role, student_processing_restriction
from ..models import ReviewAction, ReviewReason, ReviewTask, Role
from ..services.grader import HttpGraderClient
from ..services.reading_assistance import (
    ReadingAssistance,
    has_reading_material,
    is_open_reading_task,
    reading_assistance,
    sources_allow_assistance,
)
from ..services.reviews import (
    ReviewAccessError,
    ReviewConflictError,
    ReviewValidationError,
    batch_confirm_deterministic,
    decide_review_task,
    get_teacher_review_task,
    list_teacher_review_tasks,
    publish_attempt_results,
    teacher_review_metrics,
)
from ..settings import settings


router = APIRouter(prefix="/v1/review-tasks", tags=["teacher reviews"])
publication_router = APIRouter(prefix="/v1/assignments", tags=["grade publication"])
metrics_router = APIRouter(prefix="/v1/review-metrics", tags=["teacher review metrics"])


class ReadingAssistanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(ge=0)


class ReviewDecisionRequest(BaseModel):
    action: ReviewAction
    version: int = Field(ge=0)
    score: float | None = None
    reason: str | None = Field(default=None, max_length=2_000)


class BatchConfirmRequest(BaseModel):
    task_ids: list[UUID] = Field(min_length=1)


@metrics_router.get("")
def teacher_review_metrics_route(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
    from_at: Annotated[datetime | None, Query(alias="from")] = None,
    to_at: Annotated[datetime | None, Query(alias="to")] = None,
    class_id: UUID | None = None,
    assignment_id: UUID | None = None,
) -> dict[str, object]:
    if from_at is not None and to_at is not None and from_at > to_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="from must not be later than to",
        )
    return teacher_review_metrics(
        session,
        tenant_id=UUID(principal.tenant_id),
        teacher_id=UUID(principal.user_id),
        from_at=from_at,
        to_at=to_at,
        class_id=class_id,
        assignment_id=assignment_id,
    )


@router.get("")
def list_review_tasks_route(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
    class_id: UUID | None = None,
    assignment_id: UUID | None = None,
    subject: str | None = None,
    question_type: str | None = None,
    reason: Annotated[ReviewReason | None, Query()] = None,
) -> dict[str, list[dict[str, object]]]:
    tasks = list_teacher_review_tasks(
        session,
        tenant_id=UUID(principal.tenant_id),
        teacher_id=UUID(principal.user_id),
        class_id=class_id,
        assignment_id=assignment_id,
        subject=subject,
        question_type=question_type,
        reason=reason,
    )
    return {"review_tasks": tasks}


def _teacher_task(session: Session, principal: CurrentPrincipal, task_id: UUID) -> ReviewTask:
    try:
        return get_teacher_review_task(
            session,
            tenant_id=UUID(principal.tenant_id),
            teacher_id=UUID(principal.user_id),
            task_id=task_id,
        )
    except ReviewAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None


def _processing_allowed(session: Session, task: ReviewTask) -> bool:
    return not student_processing_restriction(
        session, task.attempt_answer.attempt.student_id
    ) and sources_allow_assistance(session, task)


@router.get("/{task_id}")
def get_review_task_route(
    task_id: UUID,
    response: Response,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    response.headers["Cache-Control"] = "private, no-store"
    task = _teacher_task(session, principal, task_id)
    run = task.grading_run
    version = run.question_version
    return {
        "prompt": version.prompt,
        "reading_material": version.reading_material,
        "id": str(task.id),
        "reason": task.reason.value,
        "status": task.status.value,
        "version": task.version,
        "answer": run.answer_snapshot_json,
        "reading_assist_available": (
            settings.reading_assist_enabled
            and is_open_reading_task(task)
            and _processing_allowed(session, task)
            and has_reading_material(task)
        ),
        "rule_snapshot": run.rule_snapshot_json,
        "grading": {
            "decision": run.decision,
            "score": run.score,
            "max_score": run.max_score,
            "confidence": run.confidence,
            "requires_review": run.requires_review,
            "evidence": run.evidence_json,
        },
        "signals": [
            {
                "kind": signal.kind,
                "code": signal.code,
                "passed": signal.passed,
                "score": signal.score,
                "max_score": signal.max_score,
                "evidence": signal.evidence_json,
            }
            for signal in run.signals
        ],
        "decisions": [
            {
                "action": decision.action.value,
                "original_score": decision.original_score,
                "final_score": decision.final_score,
                "reason": decision.reason,
                "task_version": decision.task_version,
                "created_at": decision.created_at.isoformat(),
            }
            for decision in task.decisions
        ],
    }


@router.post("/{task_id}/reading-assistance")
def reading_assistance_route(
    task_id: UUID,
    body: ReadingAssistanceRequest,
    response: Response,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> ReadingAssistance:
    response.headers["Cache-Control"] = "private, no-store"

    def authorized_task() -> ReviewTask:
        task = _teacher_task(session, principal, task_id)
        if not settings.reading_assist_enabled:
            raise HTTPException(status_code=503, detail="reading assistance unavailable")
        if task.version != body.version or not is_open_reading_task(task):
            raise HTTPException(status_code=409, detail="review task changed")
        if not _processing_allowed(session, task):
            raise HTTPException(status_code=403, detail="data processing restricted")
        return task

    run = authorized_task().grading_run
    run_id, rule, answer = run.id, run.rule_snapshot_json, run.answer_snapshot_json
    question = run.question_version
    question_version_id, prompt, material = question.id, question.prompt, question.reading_material
    # Do not hold a connection while the model runs. Recheck permissions and task
    # state in a fresh transaction before serving potentially stale advice.
    session.rollback()
    try:
        result = reading_assistance(
            HttpGraderClient(settings.grader_base_url),
            task_id=str(task_id),
            version=body.version,
            rule=rule,
            answer=answer,
            prompt=prompt,
            reading_material=material,
        )
    except Exception:
        # Validation and transport errors can include model output or student text.
        raise HTTPException(status_code=503, detail="reading assistance unavailable") from None
    current = authorized_task().grading_run
    if (
        current.id != run_id
        or current.question_version_id != question_version_id
        or current.question_version.prompt != prompt
        or current.question_version.reading_material != material
        or current.rule_snapshot_json != rule
        or current.answer_snapshot_json != answer
    ):
        raise HTTPException(status_code=409, detail="review task changed")
    return result


@router.post("/{task_id}/decisions", status_code=status.HTTP_201_CREATED)
def decide_review_task_route(
    task_id: UUID,
    body: ReviewDecisionRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            decision = decide_review_task(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                task_id=task_id,
                action=body.action,
                version=body.version,
                score=body.score,
                reason=body.reason,
            )
    except ReviewAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except ReviewConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="review task changed"
        ) from None
    except ReviewValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return {
        "id": str(decision.id),
        "action": decision.action.value,
        "original_score": decision.original_score,
        "final_score": decision.final_score,
        "task_version": decision.task_version,
    }


@router.post("/batch-confirm", status_code=status.HTTP_201_CREATED)
def batch_confirm_route(
    assignment_id: UUID,
    body: BatchConfirmRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict[str, object]]]:
    try:
        session.rollback()
        with session.begin():
            decisions = batch_confirm_deterministic(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
                task_ids=body.task_ids,
            )
    except ReviewAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except ReviewConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="task is not batch eligible"
        ) from None
    return {
        "decisions": [
            {"id": str(decision.id), "action": decision.action.value} for decision in decisions
        ]
    }


@publication_router.post(
    "/{assignment_id}/attempts/{attempt_id}/publish-results", status_code=status.HTTP_201_CREATED
)
def publish_attempt_results_route(
    assignment_id: UUID,
    attempt_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            publication = publish_attempt_results(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
                attempt_id=attempt_id,
            )
    except ReviewAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except ReviewConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="attempt is not publishable"
        ) from None
    return {"id": str(publication.id), "status": "published"}
