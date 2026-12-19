from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from ..auth import CurrentPrincipal
from ..db import get_session
from ..dependencies import require_role, require_student_processing_allowed
from ..models import (
    AppealStatus,
    Assignment,
    AssignmentItem,
    AssignmentStatus,
    AttemptAnswer,
    AttemptStatus,
    Classroom,
    Enrollment,
    GradePublication,
    GradingRun,
    ReviewAppeal,
    Role,
    StudentAttempt,
    User,
)
from ..services.assignment_results import AssignmentResults, teacher_assignment_results
from ..services.assignments import (
    AnswerConflictError,
    AssignmentAccessError,
    AssignmentDeadlineError,
    AssignmentStateError,
    AssignmentValidationError,
    MathAnswerValidationError,
    SubmissionConflictError,
    add_assignment_item,
    correction_attempt_chain,
    create_assignment,
    delete_assignment,
    get_student_assignment,
    get_teacher_assignment,
    is_mathjson_item,
    list_student_assignments,
    publish_assignment,
    replace_assignment_items,
    save_answer,
    student_assignment_status,
    submit_attempt,
    void_assignment,
)
from ..services.personal_practice import get_practice_items
from ..services.reviews import published_student_grading

router = APIRouter(prefix="/v1/assignments", tags=["assignments"])
student_router = APIRouter(prefix="/v1/student", tags=["student assignments"])


class CreateAssignmentRequest(BaseModel):
    class_id: UUID
    title: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=30)
    due_at: datetime
    submission_rule: dict[str, object]
    question_version_ids: list[UUID]


class UpdateAssignmentRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime
    submission_rule: dict[str, object]
    question_version_ids: list[UUID]


class AddAssignmentItemRequest(BaseModel):
    question_version_id: UUID
    position: int = Field(ge=1)


class SaveAnswerRequest(BaseModel):
    answer: dict[str, object]
    version: int = Field(ge=0)


@router.get("")
def list_teacher_assignments_route(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict[str, object]]]:
    assignments = session.execute(
        select(
            Assignment,
            Classroom.name,
            func.count(User.id.distinct()),
            func.count(StudentAttempt.student_id.distinct()),
        )
        .join(Classroom, Classroom.id == Assignment.class_id)
        .outerjoin(Enrollment, Enrollment.class_id == Assignment.class_id)
        .outerjoin(
            User,
            and_(
                User.id == Enrollment.student_id,
                User.tenant_id == Assignment.tenant_id,
                User.role == Role.STUDENT,
            ),
        )
        .outerjoin(
            StudentAttempt,
            and_(
                StudentAttempt.assignment_id == Assignment.id,
                StudentAttempt.student_id == User.id,
                StudentAttempt.tenant_id == Assignment.tenant_id,
                StudentAttempt.status == AttemptStatus.SUBMITTED,
            ),
        )
        .where(
            Assignment.tenant_id == UUID(principal.tenant_id),
            Assignment.created_by_user_id == UUID(principal.user_id),
        )
        .group_by(Assignment.id, Classroom.name)
        .order_by(Assignment.due_at, Assignment.id)
    )
    return {
        "assignments": [
            {
                "id": str(assignment.id),
                "title": assignment.title,
                "subject": assignment.subject,
                "class_id": str(assignment.class_id),
                "class_name": class_name,
                "due_at": _iso8601_utc(assignment.due_at),
                "status": assignment.status.value,
                "student_count": student_count,
                "submitted_count": submitted_count,
            }
            for assignment, class_name, student_count, submitted_count in assignments
        ]
    }


@router.get("/{assignment_id}")
def get_teacher_assignment_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        assignment = get_teacher_assignment(
            session,
            tenant_id=UUID(principal.tenant_id),
            teacher_id=UUID(principal.user_id),
            assignment_id=assignment_id,
        )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    return {
        "id": str(assignment.id),
        "title": assignment.title,
        "subject": assignment.subject,
        "class_id": str(assignment.class_id),
        "due_at": _iso8601_utc(assignment.due_at),
        "submission_rule": assignment.submission_rule_json,
        "status": assignment.status.value,
        "question_version_ids": [
            str(item.question_version_id)
            for item in sorted(assignment.items, key=lambda item: item.position)
        ],
    }


def _iso8601_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


@router.post("", status_code=status.HTTP_201_CREATED)
def create_assignment_route(
    body: CreateAssignmentRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            assignment = create_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                class_id=body.class_id,
                title=body.title,
                subject=body.subject,
                due_at=body.due_at,
                submission_rule_json=body.submission_rule,
                question_version_ids=body.question_version_ids,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return {
        "id": str(assignment.id),
        "status": assignment.status.value,
        "positions": [item.position for item in assignment.items],
    }


@router.put("/{assignment_id}")
def update_assignment_route(
    assignment_id: UUID,
    body: UpdateAssignmentRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            assignment = get_teacher_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            if assignment.status.value != "draft":
                raise AssignmentStateError("only draft assignments can be updated")
            assignment.title = body.title
            assignment.due_at = body.due_at
            assignment.submission_rule_json = body.submission_rule
            items = replace_assignment_items(
                session,
                assignment,
                teacher_id=UUID(principal.user_id),
                question_version_ids=body.question_version_ids,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except AssignmentValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return {
        "id": str(assignment.id),
        "status": assignment.status.value,
        "positions": [item.position for item in items],
    }


@router.post("/{assignment_id}/items", status_code=status.HTTP_201_CREATED)
def add_assignment_item_route(
    assignment_id: UUID,
    body: AddAssignmentItemRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str | int]:
    try:
        session.rollback()
        with session.begin():
            assignment = get_teacher_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            item = add_assignment_item(
                session,
                assignment,
                teacher_id=UUID(principal.user_id),
                question_version_id=body.question_version_id,
                position=body.position,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except AssignmentValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return {"id": str(item.id), "position": item.position}


@router.post("/{assignment_id}/publish")
def publish_assignment_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            assignment = get_teacher_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            published = publish_assignment(session, assignment, teacher_id=UUID(principal.user_id))
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(published.id), "status": published.status.value}


@router.delete("/{assignment_id}")
def delete_assignment_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            assignment = get_teacher_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            deleted = delete_assignment(session, assignment, teacher_id=UUID(principal.user_id))
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(deleted.id), "status": deleted.status.value}


@router.post("/{assignment_id}/void")
def void_assignment_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    try:
        session.rollback()
        with session.begin():
            assignment = get_teacher_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                teacher_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            voided = void_assignment(session, assignment, teacher_id=UUID(principal.user_id))
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"id": str(voided.id), "status": voided.status.value}


@router.get("/{assignment_id}/results")
def get_teacher_assignment_results_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> AssignmentResults:
    try:
        assignment = get_teacher_assignment(
            session,
            tenant_id=UUID(principal.tenant_id),
            teacher_id=UUID(principal.user_id),
            assignment_id=assignment_id,
        )
        if assignment.status is not AssignmentStatus.PUBLISHED:
            raise AssignmentAccessError()
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    return teacher_assignment_results(session, assignment)


@router.get("/{assignment_id}/attempts/{attempt_id}/grading-runs")
def list_teacher_grading_runs_route(
    assignment_id: UUID,
    attempt_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.TEACHER))],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict[str, object]]]:
    try:
        assignment = get_teacher_assignment(
            session,
            tenant_id=UUID(principal.tenant_id),
            teacher_id=UUID(principal.user_id),
            assignment_id=assignment_id,
        )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    runs = list(
        session.scalars(
            select(GradingRun)
            .join(AttemptAnswer)
            .join(AssignmentItem)
            .where(
                AttemptAnswer.attempt_id == attempt_id,
                AssignmentItem.assignment_id == assignment.id,
            )
            .order_by(GradingRun.created_at, GradingRun.id)
        )
    )
    return {
        "grading_runs": [
            {
                "id": str(run.id),
                "attempt_answer_id": str(run.attempt_answer_id),
                "decision": run.decision,
                "score": run.score,
                "max_score": run.max_score,
                "confidence": run.confidence,
                "requires_review": run.requires_review,
                "policy_version": run.policy_version,
                "grader_version": run.grader_version,
                "dependency_versions": run.dependency_versions_json,
                "thresholds": run.thresholds_json,
                "rule_snapshot": run.rule_snapshot_json,
                "answer_snapshot": run.answer_snapshot_json,
                "evidence": run.evidence_json,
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
            }
            for run in runs
        ]
    }


@student_router.get("/practice")
def student_practice_route(
    response: Response,
    principal: Annotated[CurrentPrincipal, Depends(require_student_processing_allowed)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict]]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "items": get_practice_items(
            session, tenant_id=UUID(principal.tenant_id), student_id=UUID(principal.user_id)
        )
    }


@student_router.get("/assignments")
def list_student_assignments_route(
    principal: Annotated[CurrentPrincipal, Depends(require_student_processing_allowed)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[dict[str, str]]]:
    grouped = list_student_assignments(
        session, tenant_id=UUID(principal.tenant_id), student_id=UUID(principal.user_id)
    )
    return {
        key: [
            _assignment_summary(assignment, student_status) for assignment, student_status in value
        ]
        for key, value in grouped.items()
    }


@student_router.get("/assignments/{assignment_id}")
def get_student_assignment_route(
    assignment_id: UUID,
    principal: Annotated[CurrentPrincipal, Depends(require_student_processing_allowed)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            assignment, attempt = get_student_assignment(
                session,
                tenant_id=UUID(principal.tenant_id),
                student_id=UUID(principal.user_id),
                assignment_id=assignment_id,
            )
            items = list(
                session.scalars(
                    select(AssignmentItem)
                    .where(AssignmentItem.assignment_id == assignment.id)
                    .order_by(AssignmentItem.position)
                )
            )
            correction_chain = correction_attempt_chain(session, original_attempt_id=attempt.id)
            active_attempt = correction_chain[-1][1] if correction_chain else attempt
            if any(
                child.student_id != attempt.student_id
                or child.assignment_id != assignment.id
                or child.tenant_id != assignment.tenant_id
                for _, child, _ in correction_chain
            ):
                raise AssignmentAccessError()
            answers = {
                answer.assignment_item_id: answer
                for answer in session.scalars(
                    select(AttemptAnswer).where(AttemptAnswer.attempt_id == active_attempt.id)
                )
            }
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    # A new correction may still be a draft. Only show feedback from a published attempt.
    grading_attempt_id = next(
        (child.id for _, child, publication in reversed(correction_chain) if publication),
        None,
    )
    if grading_attempt_id is None:
        grading_attempt_id = session.scalar(
            select(GradePublication.attempt_id).where(GradePublication.attempt_id == attempt.id)
        )
    _, student_status = student_assignment_status(
        assignment,
        attempt,
        active_attempt if correction_chain and grading_attempt_id != active_attempt.id else None,
        published=grading_attempt_id is not None,
    )
    response: dict[str, object] = {
        **_assignment_summary(assignment, student_status),
        "has_open_appeal": session.scalar(
            select(
                select(ReviewAppeal.id)
                .where(
                    ReviewAppeal.original_attempt_id == active_attempt.id,
                    ReviewAppeal.student_id == active_attempt.student_id,
                    ReviewAppeal.status == AppealStatus.OPEN,
                )
                .exists()
            )
        ),
        "attempt": {
            "id": str(active_attempt.id),
            "attempt_number": active_attempt.attempt_number,
            "status": active_attempt.status.value,
        },
        "items": [
            {
                "id": str(item.id),
                "question_version_id": str(item.question_version_id),
                "prompt": item.question_version.prompt,
                "reading_material": item.question_version.reading_material,
                "position": item.position,
                "input": _item_input(item),
                "answer": answers[item.id].answer_json if item.id in answers else None,
                "version": answers[item.id].version if item.id in answers else 0,
            }
            for item in items
        ],
    }
    if grading_attempt_id is not None:
        response["grading"] = published_student_grading(session, attempt_id=grading_attempt_id)
    response["corrections"] = [
        {
            "attempt_id": str(correction.correction_attempt_id),
            "status": (
                "published"
                if publication_id is not None
                else (
                    "correction_required"
                    if correction_attempt.status is AttemptStatus.DRAFT
                    else "correction_pending_review"
                )
            ),
        }
        for correction, correction_attempt, publication_id in correction_chain
    ]
    return response


@student_router.put("/attempts/{attempt_id}/answers/{assignment_item_id}")
def save_answer_route(
    attempt_id: UUID,
    assignment_item_id: UUID,
    body: SaveAnswerRequest,
    principal: Annotated[CurrentPrincipal, Depends(require_student_processing_allowed)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, object]:
    try:
        session.rollback()
        with session.begin():
            answer = save_answer(
                session,
                tenant_id=UUID(principal.tenant_id),
                student_id=UUID(principal.user_id),
                attempt_id=attempt_id,
                assignment_item_id=assignment_item_id,
                answer_json=body.answer,
                expected_version=body.version,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AnswerConflictError as error:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "current": {"answer": error.answer.answer_json, "version": error.answer.version}
            },
        )
    except AssignmentDeadlineError as error:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": error.code, "message": str(error)},
        )
    except AssignmentStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except MathAnswerValidationError as error:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": error.code, "message": str(error)},
        )
    return {"answer": answer.answer_json, "version": answer.version}


@student_router.post("/assignments/{assignment_id}/submit")
def submit_assignment_route(
    assignment_id: UUID,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: CurrentPrincipal = Depends(require_student_processing_allowed),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    if idempotency_key is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is required"
        )
    try:
        key = str(UUID(idempotency_key))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is invalid"
        ) from None
    try:
        session.rollback()
        with session.begin():
            _, response = submit_attempt(
                session,
                tenant_id=UUID(principal.tenant_id),
                student_id=UUID(principal.user_id),
                assignment_id=assignment_id,
                idempotency_key=key,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentDeadlineError as error:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": error.code, "message": str(error)},
        )
    except SubmissionConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return response


@student_router.post("/attempts/{attempt_id}/submit")
def submit_correction_attempt_route(
    attempt_id: UUID,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: CurrentPrincipal = Depends(require_student_processing_allowed),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    if idempotency_key is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is required"
        )
    try:
        key = str(UUID(idempotency_key))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is invalid"
        ) from None
    attempt = session.get(StudentAttempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource not found")
    try:
        session.rollback()
        with session.begin():
            _, response = submit_attempt(
                session,
                tenant_id=UUID(principal.tenant_id),
                student_id=UUID(principal.user_id),
                assignment_id=attempt.assignment_id,
                attempt_id=attempt_id,
                idempotency_key=key,
            )
    except AssignmentAccessError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="resource not found"
        ) from None
    except AssignmentDeadlineError as error:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": error.code, "message": str(error)},
        )
    except SubmissionConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return response


def _assignment_summary(assignment, student_status: str | None = None) -> dict[str, str]:
    due_at = assignment.due_at
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    return {
        "id": str(assignment.id),
        "title": assignment.title,
        "subject": assignment.subject,
        "due_at": due_at.isoformat(),
        "status": student_status or assignment.status.value,
    }


def _item_input(item: AssignmentItem) -> dict[str, object]:
    if not is_mathjson_item(item):
        return {"kind": "text"}
    rule = item.question_version.rule_json
    return {
        "kind": "mathjson-v1",
        "variables": rule.get("variables", []),
        "required_form": rule.get("required_form"),
    }
