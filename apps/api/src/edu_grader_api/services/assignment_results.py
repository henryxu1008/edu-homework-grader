from collections import defaultdict
from datetime import UTC, datetime
from math import fsum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, contains_eager, joinedload

from ..models import (
    AppealStatus,
    Assignment,
    AssignmentItem,
    AttemptAnswer,
    AttemptStatus,
    CorrectionAttempt,
    Enrollment,
    GradePublication,
    GradingRun,
    QuestionVersion,
    ReviewAppeal,
    ReviewDecision,
    ReviewReason,
    ReviewTask,
    ReviewTaskStatus,
    Role,
    StudentAttempt,
    User,
)


class StudentResult(BaseModel):
    student_id: UUID
    student_name: str
    attempt_id: UUID | None
    attempt_number: int | None
    submitted_at: datetime | None
    status: Literal[
        "not_submitted", "needs_review", "auto_confirmation", "ready_to_publish", "published"
    ]
    is_correction: bool
    correction_in_progress: bool
    has_open_appeal: bool
    manual_review_count: int = 0
    auto_confirmation_count: int = 0
    score: float | None = None
    max_score: float | None = None


class ItemResult(BaseModel):
    assignment_item_id: UUID
    question_version_id: UUID
    position: int
    question_type: str
    prompt: str
    graded_count: int = 0
    incorrect_count: int = 0


class AssignmentResults(BaseModel):
    assignment_id: UUID
    students: list[StudentResult]
    items: list[ItemResult]


def current_review_tasks(
    session: Session, *, attempt_ids: list[UUID], include_feedback: bool = False
) -> list[ReviewTask]:
    """Read the effective grading run and teacher decisions without loading student answers."""
    if not attempt_ids:
        return []
    run_columns = [
        GradingRun.score,
        GradingRun.max_score,
        GradingRun.grader_version,
        GradingRun.attempt_answer_id,
        GradingRun.question_version_id,
    ]
    if include_feedback:
        run_columns.append(GradingRun.evidence_json)
    statement = (
        select(ReviewTask)
        .join(AttemptAnswer, ReviewTask.attempt_answer_id == AttemptAnswer.id)
        .join(AssignmentItem, AttemptAnswer.assignment_item_id == AssignmentItem.id)
        .where(
            AttemptAnswer.attempt_id.in_(attempt_ids),
            ReviewTask.superseded_by_task_id.is_(None),
        )
        .options(
            contains_eager(ReviewTask.attempt_answer).load_only(
                AttemptAnswer.attempt_id, AttemptAnswer.assignment_item_id
            ),
            joinedload(ReviewTask.grading_run).load_only(*run_columns),
            joinedload(ReviewTask.decisions).load_only(
                ReviewDecision.action,
                ReviewDecision.final_score,
                ReviewDecision.task_version,
                ReviewDecision.created_at,
            ),
        )
        .order_by(AssignmentItem.position)
    )
    return list(session.scalars(statement).unique())


def fully_reviewed(tasks: list[ReviewTask], item_ids: set[UUID]) -> bool:
    """A publication needs exactly one resolved, non-superseded task for every item."""
    return (
        bool(tasks)
        and len(tasks) == len(item_ids)
        and {task.attempt_answer.assignment_item_id for task in tasks} == item_ids
        and all(task.status is ReviewTaskStatus.RESOLVED for task in tasks)
    )


def final_decision(task: ReviewTask) -> ReviewDecision | None:
    return max(
        task.decisions,
        key=lambda row: (row.task_version, row.created_at, row.id),
        default=None,
    )


def final_score(task: ReviewTask) -> float:
    decision = final_decision(task)
    if decision is not None and decision.final_score is not None:
        return decision.final_score
    return task.grading_run.score


def _roster(session: Session, assignment: Assignment):
    # Keep a pending correction draft separate from the last submitted grade.
    latest = (
        select(StudentAttempt.student_id, func.max(StudentAttempt.attempt_number).label("number"))
        .where(
            StudentAttempt.tenant_id == assignment.tenant_id,
            StudentAttempt.assignment_id == assignment.id,
            StudentAttempt.status == AttemptStatus.SUBMITTED,
        )
        .group_by(StudentAttempt.student_id)
        .subquery()
    )
    return session.execute(
        select(
            User.id,
            User.display_name,
            StudentAttempt,
            GradePublication.id,
            select(CorrectionAttempt.id)
            .where(CorrectionAttempt.correction_attempt_id == StudentAttempt.id)
            .exists(),
            select(CorrectionAttempt.id)
            .where(CorrectionAttempt.original_attempt_id == StudentAttempt.id)
            .exists(),
            select(ReviewAppeal.id)
            .where(
                ReviewAppeal.original_attempt_id == StudentAttempt.id,
                ReviewAppeal.student_id == User.id,
                ReviewAppeal.status == AppealStatus.OPEN,
            )
            .exists(),
        )
        .select_from(Enrollment)
        .join(User, User.id == Enrollment.student_id)
        .outerjoin(latest, latest.c.student_id == User.id)
        .outerjoin(
            StudentAttempt,
            and_(
                StudentAttempt.assignment_id == assignment.id,
                StudentAttempt.student_id == User.id,
                StudentAttempt.attempt_number == latest.c.number,
                StudentAttempt.tenant_id == assignment.tenant_id,
            ),
        )
        .outerjoin(GradePublication, GradePublication.attempt_id == StudentAttempt.id)
        .where(
            Enrollment.class_id == assignment.class_id,
            User.tenant_id == assignment.tenant_id,
            User.role == Role.STUDENT,
        )
        .order_by(User.display_name, User.id)
    ).all()


def teacher_assignment_results(session: Session, assignment: Assignment) -> AssignmentResults:
    items = {
        row.assignment_item_id: ItemResult(**row)
        for row in session.execute(
            select(
                AssignmentItem.id.label("assignment_item_id"),
                AssignmentItem.question_version_id,
                AssignmentItem.position,
                QuestionVersion.question_type,
                QuestionVersion.prompt,
            )
            .join(QuestionVersion, AssignmentItem.question_version_id == QuestionVersion.id)
            .where(AssignmentItem.assignment_id == assignment.id)
            .order_by(AssignmentItem.position)
        ).mappings()
    }
    roster = _roster(session, assignment)
    attempt_ids = [row.StudentAttempt.id for row in roster if row.StudentAttempt is not None]
    tasks_by_attempt: dict[UUID, list[ReviewTask]] = defaultdict(list)
    for task in current_review_tasks(session, attempt_ids=attempt_ids):
        tasks_by_attempt[task.attempt_answer.attempt_id].append(task)

    students: list[StudentResult] = []
    item_ids = set(items)
    for student_id, name, attempt, publication_id, corrected, correcting, appeal in roster:
        submitted_at = attempt.submitted_at if attempt else None
        if submitted_at is not None and submitted_at.tzinfo is None:
            submitted_at = submitted_at.replace(tzinfo=UTC)
        result = StudentResult(
            student_id=student_id,
            student_name=name,
            attempt_id=attempt.id if attempt else None,
            attempt_number=attempt.attempt_number if attempt else None,
            submitted_at=submitted_at,
            status="not_submitted",
            is_correction=corrected,
            correction_in_progress=correcting,
            has_open_appeal=appeal,
        )
        students.append(result)
        if attempt is None:
            continue
        tasks = tasks_by_attempt[attempt.id]
        for task in tasks:
            if task.status is ReviewTaskStatus.OPEN:
                if task.reason is ReviewReason.AUTO_CONFIRMATION:
                    result.auto_confirmation_count += 1
                else:
                    result.manual_review_count += 1
        if not fully_reviewed(tasks, item_ids):
            result.status = (
                "auto_confirmation"
                if result.auto_confirmation_count and not result.manual_review_count
                else "needs_review"
            )
            continue
        result.status = "published" if publication_id is not None else "ready_to_publish"
        result.score = fsum(final_score(task) for task in tasks)
        result.max_score = fsum(task.grading_run.max_score for task in tasks)
        for task in tasks:
            item = items[task.attempt_answer.assignment_item_id]
            item.graded_count += 1
            if final_score(task) < task.grading_run.max_score:
                item.incorrect_count += 1
    return AssignmentResults(
        assignment_id=assignment.id, students=students, items=list(items.values())
    )
