"""Student practice is a read-only projection of published work and grades."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import Row, and_, func, select
from sqlalchemy.orm import Session, load_only

from ..models import (
    Assignment,
    AssignmentItem,
    AssignmentStatus,
    AttemptStatus,
    Classroom,
    Enrollment,
    GeneratedQuestionDraft,
    GeneratedQuestionReviewDecision,
    GenerationJob,
    GradePublication,
    GradingPolicy,
    Question,
    QuestionVersion,
    Role,
    StudentAttempt,
    User,
    VersionStatus,
    utc_now,
)
from .assignment_results import current_review_tasks, final_score, fully_reviewed
from .assignments import SUBJECT_QUESTION_TYPES
from .generation import GenerationServiceError, job_variant_source


def _visible_items(session: Session, tenant_id: UUID, student_id: UUID) -> list[Row]:
    # Select the newest attempt *before* joining publications: a pending correction
    # must not allow practice against the grade of its predecessor.
    latest = (
        select(
            StudentAttempt.assignment_id, func.max(StudentAttempt.attempt_number).label("number")
        )
        .where(StudentAttempt.tenant_id == tenant_id, StudentAttempt.student_id == student_id)
        .group_by(StudentAttempt.assignment_id)
        .subquery()
    )
    completed_at = func.coalesce(StudentAttempt.submitted_at, GradePublication.published_at)
    return list(
        session.execute(
            select(
                Assignment.class_id,
                Assignment.id.label("assignment_id"),
                Assignment.title,
                Assignment.subject,
                Assignment.due_at,
                (Assignment.due_at >= utc_now()).label("on_time"),
                Assignment.submission_rule_json,
                AssignmentItem.id.label("item_id"),
                AssignmentItem.position,
                QuestionVersion.id.label("version_id"),
                QuestionVersion.question_type,
                StudentAttempt.id.label("attempt_id"),
                StudentAttempt.status,
                StudentAttempt.attempt_number,
                completed_at.label("submitted_at"),
                GradePublication.id.label("publication_id"),
            )
            .select_from(Assignment)
            .join(Classroom, Classroom.id == Assignment.class_id)
            .join(Enrollment, Enrollment.class_id == Classroom.id)
            .join(AssignmentItem, AssignmentItem.assignment_id == Assignment.id)
            .join(QuestionVersion, QuestionVersion.id == AssignmentItem.question_version_id)
            .join(Question, Question.id == QuestionVersion.question_id)
            .outerjoin(latest, latest.c.assignment_id == Assignment.id)
            .outerjoin(
                StudentAttempt,
                and_(
                    StudentAttempt.assignment_id == Assignment.id,
                    StudentAttempt.student_id == student_id,
                    StudentAttempt.tenant_id == tenant_id,
                    StudentAttempt.attempt_number == latest.c.number,
                ),
            )
            .outerjoin(GradePublication, GradePublication.attempt_id == StudentAttempt.id)
            .where(
                Assignment.tenant_id == tenant_id,
                Assignment.status == AssignmentStatus.PUBLISHED,
                Classroom.tenant_id == tenant_id,
                Enrollment.student_id == student_id,
                Question.tenant_id == tenant_id,
                QuestionVersion.status == VersionStatus.PUBLISHED,
            )
            .order_by(completed_at, Assignment.id, AssignmentItem.position)
        )
    )


def _variant_sources(session: Session, tenant_id: UUID, items: list[Row]) -> dict[UUID, Row]:
    """Use the accepted version and exact source pair, never a title or prompt match."""
    decision = GeneratedQuestionReviewDecision
    draft = GeneratedQuestionDraft
    versions = {item.version_id for item in items}
    by_id = {item.item_id: item for item in items}
    sources = {}
    for version_id, job in session.execute(
        select(decision.accepted_question_version_id, GenerationJob)
        .select_from(decision)
        .join(draft, draft.id == decision.generated_question_draft_id)
        .join(GenerationJob, GenerationJob.id == draft.job_id)
        .join(User, User.id == decision.actor_user_id)
        .options(load_only(GenerationJob.distribution_json))
        .where(
            decision.accepted_question_version_id.in_(versions),
            decision.action == "accept",
            draft.teacher_state == "accepted",
            GenerationJob.tenant_id == tenant_id,
            User.tenant_id == tenant_id,
            User.role == Role.TEACHER,
        )
    ):
        try:
            source = job_variant_source(job)
        except GenerationServiceError:
            continue
        if (
            source is not None
            and (original := by_id.get(source.assignment_item_id))
            and original.assignment_id == source.assignment_id
        ):
            sources[version_id] = original
    return sources


def _location(item: Row) -> dict:
    return {
        "assignment_id": str(item.assignment_id),
        "item_id": str(item.item_id),
        "assignment_title": item.title,
        "position": item.position,
    }


def _published_outcomes(session: Session, items: list[Row]) -> dict[UUID, bool]:
    """A missing entry means this item is not eligible for student feedback."""
    item_ids = defaultdict(set)
    for item in items:
        if item.publication_id and item.status == AttemptStatus.SUBMITTED:
            item_ids[item.attempt_id].add(item.item_id)
    tasks = defaultdict(list)
    for task in current_review_tasks(session, attempt_ids=list(item_ids)):
        tasks[task.attempt_answer.attempt_id].append(task)
    return {
        task.attempt_answer.assignment_item_id: final_score(task) < task.grading_run.max_score
        for attempt_id, ids in item_ids.items()
        if fully_reviewed(tasks[attempt_id], ids)
        for task in tasks[attempt_id]
    }


def _can_submit(item: Row) -> bool:
    if item.question_type not in SUBJECT_QUESTION_TYPES.get(item.subject, ()):
        return False
    if not item.on_time and item.submission_rule_json.get("allow_late") is not True:
        return False
    return item.attempt_id is None or (
        item.attempt_number == 1 and item.status == AttemptStatus.DRAFT
    )


def _supports_self_check(question_type: str, policy_version: str | None) -> bool:
    # Legacy E1@1 and E4@1 questions remain readable but have no automatic grader.
    return question_type == "M1" or (question_type, policy_version) in {
        ("M2", "2"),
        ("E1", "2"),
        ("E4", "2"),
        ("E4", "3"),
    }


def get_practice_items(session: Session, *, tenant_id: UUID, student_id: UUID) -> list[dict]:
    """Rank remaining mistakes and authorize self-checks without a formal target."""
    items = _visible_items(session, tenant_id, student_id)
    missed = _published_outcomes(session, items)
    if not any(missed.values()):
        return []
    sources = _variant_sources(session, tenant_id, items)
    # Progress and recommendations stay in the same class. Protection against
    # practising an active graded question applies across all enrolled classes.
    blocked = set()
    targets = {}
    mistakes = {}
    for item in items:
        key = (item.class_id, item.version_id)
        source = sources.get(item.version_id)
        origin = None
        if (
            source
            and source.class_id == item.class_id
            and source.subject == item.subject
            and source.question_type == item.question_type
            and source.item_id in missed
        ):
            origin = (source.class_id, source.version_id)
        if item.item_id not in missed:
            blocked.add(item.version_id)
            if _can_submit(item):
                for match, kind in ((key, "repeat"), (origin, "variant")):
                    if match is None:
                        continue
                    rank = (kind != "variant", item.due_at, item.item_id)
                    if match not in targets or rank < targets[match][0]:
                        targets[match] = (rank, _location(item) | {"kind": kind})
            continue
        if not missed[item.item_id]:
            mistakes.pop(key, None)
            if origin:
                mistakes.pop(origin, None)
        else:
            count = mistakes[key][0] + 1 if key in mistakes else 1
            mistakes[key] = (count, item)

    ranked = sorted(
        mistakes.values(),
        key=lambda row: (row[0], row[1].submitted_at, -row[1].position),
        reverse=True,
    )
    result = []
    for count, item in ranked:
        key = (item.class_id, item.version_id)
        if item.question_type not in SUBJECT_QUESTION_TYPES.get(item.subject, ()):
            continue
        if item.version_id in blocked and key not in targets:
            continue
        result.append((item, count, targets[key][1] if key in targets else None))
        if len(result) == 20:
            break
    if not result:
        return []
    content = {
        version.id: version
        for version in session.execute(
            select(
                QuestionVersion.id,
                QuestionVersion.prompt,
                QuestionVersion.reading_material,
                GradingPolicy.policy_version,
            )
            .outerjoin(GradingPolicy, GradingPolicy.id == QuestionVersion.grading_policy_id)
            .where(QuestionVersion.id.in_([item.version_id for item, _, _ in result]))
        )
    }
    return [
        _location(item)
        | {
            "subject": item.subject,
            "question_type": item.question_type,
            "prompt": content[item.version_id].prompt,
            "reading_material": content[item.version_id].reading_material,
            "can_check": target is None
            and _supports_self_check(item.question_type, content[item.version_id].policy_version),
            "can_check_math": item.question_type == "M2"
            and content[item.version_id].policy_version == "2",
            "miss_count": count,
            "target": target,
        }
        for item, count, target in result
    ]
