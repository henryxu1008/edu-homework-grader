from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import append_audit_event
from ..models import (
    AppealStatus,
    Assignment,
    ClassTeacher,
    CorrectionAttempt,
    GradePublication,
    ReviewAppeal,
    StudentAttempt,
    utc_now,
)


class AppealAccessError(Exception):
    pass


class AppealConflictError(Exception):
    pass


def decide_appeal(
    session: Session,
    *,
    tenant_id: UUID,
    teacher_id: UUID,
    appeal_id: UUID,
    approve: bool,
    version: int,
    reason: str | None,
) -> CorrectionAttempt | None:
    row = session.execute(
        select(ReviewAppeal, StudentAttempt)
        .join(StudentAttempt, ReviewAppeal.original_attempt_id == StudentAttempt.id)
        .join(Assignment, StudentAttempt.assignment_id == Assignment.id)
        .join(ClassTeacher, ClassTeacher.class_id == Assignment.class_id)
        .where(
            ReviewAppeal.id == appeal_id,
            ReviewAppeal.student_id == StudentAttempt.student_id,
            StudentAttempt.tenant_id == tenant_id,
            Assignment.tenant_id == tenant_id,
            ClassTeacher.teacher_id == teacher_id,
        )
        .with_for_update(of=ReviewAppeal)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise AppealAccessError()
    appeal, original = row
    if appeal.status is not AppealStatus.OPEN or appeal.version != version:
        raise AppealConflictError()
    if not approve and not (reason and reason.strip()):
        raise ValueError("reason is required")
    appeal.version += 1
    appeal.decided_by_user_id = teacher_id
    appeal.decided_at = utc_now()
    link = None
    metadata = {"original_attempt_id": str(original.id)}
    if approve:
        correction = StudentAttempt(
            tenant_id=tenant_id,
            assignment_id=original.assignment_id,
            student_id=original.student_id,
            attempt_number=original.attempt_number + 1,
        )
        session.add(correction)
        session.flush()
        link = CorrectionAttempt(
            original_attempt_id=original.id,
            correction_attempt_id=correction.id,
            appeal_id=appeal.id,
        )
        session.add(link)
        appeal.status = AppealStatus.APPROVED
        metadata["correction_attempt_id"] = str(correction.id)
    else:
        appeal.status = AppealStatus.REJECTED
        appeal.decision_reason = reason.strip()
    append_audit_event(
        session,
        tenant_id=tenant_id,
        actor_user_id=teacher_id,
        event_type="appeal.approved" if approve else "appeal.rejected",
        target_type="review_appeal",
        target_id=appeal.id,
        metadata=metadata,
    )
    return link


def create_student_appeal(
    session: Session, *, tenant_id: UUID, student_id: UUID, attempt_id: UUID, reason: str
) -> ReviewAppeal:
    attempt = session.scalar(
        select(StudentAttempt)
        .where(
            StudentAttempt.id == attempt_id,
            StudentAttempt.tenant_id == tenant_id,
            StudentAttempt.student_id == student_id,
        )
        .with_for_update()
    )
    if (
        attempt is None
        or session.scalar(
            select(GradePublication.id).where(GradePublication.attempt_id == attempt_id)
        )
        is None
    ):
        raise AppealAccessError()
    if (
        session.scalar(
            select(ReviewAppeal.id).where(
                ReviewAppeal.original_attempt_id == attempt_id,
                ReviewAppeal.status.in_([AppealStatus.OPEN, AppealStatus.APPROVED]),
            )
        )
        is not None
    ):
        raise AppealConflictError()
    appeal = ReviewAppeal(original_attempt_id=attempt_id, student_id=student_id, reason=reason)
    session.add(appeal)
    session.flush()
    append_audit_event(
        session,
        tenant_id=tenant_id,
        actor_user_id=student_id,
        event_type="appeal.created",
        target_type="review_appeal",
        target_id=appeal.id,
        metadata={"original_attempt_id": str(attempt_id)},
    )
    return appeal
