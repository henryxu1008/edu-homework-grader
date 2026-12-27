"""Student practice is a read-only projection of published work and grades."""

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime
from math import isfinite
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import Row, and_, func, select
from sqlalchemy.orm import Session, load_only

from ..models import (
    ACTIVE_PRIVACY_REQUEST_STATUSES,
    AppealStatus,
    Assignment,
    AssignmentItem,
    AssignmentStatus,
    AttemptStatus,
    Classroom,
    CorrectionAttempt,
    CurriculumActivityType,
    CurriculumObjective,
    CurriculumObjectiveRevision,
    CurriculumProfileStatus,
    CurriculumRevisionStatus,
    Enrollment,
    GeneratedQuestionDraft,
    GeneratedQuestionReviewDecision,
    GenerationJob,
    GradePublication,
    GradingPolicy,
    GuardianConsentStatus,
    PrivacyRequest,
    Question,
    QuestionVersion,
    ReviewAction,
    ReviewAppeal,
    ReviewDecision,
    Role,
    StudentAttempt,
    StudentGuardianConsent,
    User,
    VersionStatus,
    utc_now,
)
from .assignment_results import current_review_tasks, final_decision, fully_reviewed
from .assignments import SUBJECT_QUESTION_TYPES
from .generation import GenerationServiceError, job_variant_source
from .practice_events import PracticeEvent, as_utc
from .practice_follow_up import (
    FOLLOW_UP_VERSION,
    FollowUp,
    NextStep,
    Work,
    days_until,
    next_step,
    replay_follow_up,
)
from .practice_mastery import Mastery, replay_mastery
from .question_fingerprints import FINGERPRINT_VERSION

ITEM_LIMIT = 20
PRACTICE_LIMIT = 3


class _Objective(NamedTuple):
    class_id: UUID
    class_name: str
    subject: str
    revision_id: UUID
    knowledge_point: str


def _visible_items(session: Session, tenant_id: UUID, student_id: UUID) -> list[Row]:
    # Select the newest attempt *before* joining publications: a pending correction
    # must not allow practice against the grade of its predecessor.
    latest = (
        select(
            StudentAttempt.assignment_id,
            func.max(StudentAttempt.attempt_number).label("number"),
            func.min(StudentAttempt.started_at).label("first_opened_at"),
        )
        .where(
            StudentAttempt.tenant_id == tenant_id,
            StudentAttempt.student_id == student_id,
        )
        .group_by(StudentAttempt.assignment_id)
        .subquery()
    )
    completed_at = func.coalesce(StudentAttempt.submitted_at, GradePublication.published_at)
    return list(
        session.execute(
            select(
                Assignment.class_id,
                Classroom.name.label("class_name"),
                Assignment.id.label("assignment_id"),
                Assignment.title,
                Assignment.subject,
                Assignment.due_at,
                (Assignment.due_at >= utc_now()).label("on_time"),
                Assignment.submission_rule_json,
                AssignmentItem.id.label("item_id"),
                AssignmentItem.position,
                QuestionVersion.id.label("version_id"),
                QuestionVersion.question_id,
                QuestionVersion.fingerprint_version,
                QuestionVersion.normalized_prompt_hash,
                QuestionVersion.question_type,
                GradingPolicy.policy_version,
                StudentAttempt.id.label("attempt_id"),
                latest.c.first_opened_at,
                StudentAttempt.started_at,
                StudentAttempt.status,
                StudentAttempt.attempt_number,
                completed_at.label("submitted_at"),
                GradePublication.id.label("publication_id"),
                GradePublication.published_at.label("published_at"),
            )
            .select_from(Assignment)
            .join(Classroom, Classroom.id == Assignment.class_id)
            .join(Enrollment, Enrollment.class_id == Classroom.id)
            .join(User, User.id == Enrollment.student_id)
            .join(
                StudentGuardianConsent, StudentGuardianConsent.student_id == Enrollment.student_id
            )
            .join(AssignmentItem, AssignmentItem.assignment_id == Assignment.id)
            .join(
                QuestionVersion,
                QuestionVersion.id == AssignmentItem.question_version_id,
            )
            .join(Question, Question.id == QuestionVersion.question_id)
            .outerjoin(GradingPolicy, GradingPolicy.id == QuestionVersion.grading_policy_id)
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
                # Authorize the source snapshot itself, including direct service callers.
                User.tenant_id == tenant_id,
                User.role == Role.STUDENT,
                StudentGuardianConsent.status.in_(
                    (GuardianConsentStatus.GRANTED, GuardianConsentStatus.NOT_REQUIRED)
                ),
                ~select(PrivacyRequest.id)
                .where(
                    PrivacyRequest.student_id == student_id,
                    PrivacyRequest.status.in_(ACTIVE_PRIVACY_REQUEST_STATUSES),
                )
                .exists(),
                Question.tenant_id == tenant_id,
                QuestionVersion.status == VersionStatus.PUBLISHED,
            )
            .order_by(completed_at, Assignment.id, AssignmentItem.position)
        )
    )


def _accepted_links(
    session: Session, tenant_id: UUID, items: list[Row]
) -> tuple[dict[UUID, _Objective], dict[UUID, Row]]:
    """Map assigned items via the teacher's exact accepted version, never prompt similarity."""
    decision = GeneratedQuestionReviewDecision
    draft = GeneratedQuestionDraft
    revision = CurriculumObjectiveRevision
    objective = CurriculumObjective
    by_version = defaultdict(list)
    by_id = {item.item_id: item for item in items}
    for item in items:
        by_version[item.version_id].append(item)
    objectives = {}
    sources = {}
    accepted = session.execute(
        select(
            decision.accepted_question_version_id,
            GenerationJob,
            revision.id,
            revision.allowed_question_types,
            objective.subject,
            objective.knowledge_point,
            objective.code,
            and_(
                GenerationJob.curriculum_profile_id == objective.profile_id,
                objective.status == CurriculumProfileStatus.ACTIVE,
                revision.status == CurriculumRevisionStatus.ACTIVE,
                revision.activity_type == CurriculumActivityType.SCORED_QUESTION,
            ).label("active_mapping"),
        )
        .select_from(decision)
        .join(draft, draft.id == decision.generated_question_draft_id)
        .join(GenerationJob, GenerationJob.id == draft.job_id)
        .join(User, User.id == decision.actor_user_id)
        .join(revision, revision.id == GenerationJob.curriculum_objective_revision_id)
        .join(objective, objective.id == revision.objective_id)
        .options(load_only(GenerationJob.distribution_json, GenerationJob.subject))
        .where(
            decision.accepted_question_version_id.in_(by_version),
            decision.action == "accept",
            draft.teacher_state == "accepted",
            GenerationJob.tenant_id == tenant_id,
            User.tenant_id == tenant_id,
            User.role == Role.TEACHER,
        )
    )
    # More than one accepted mapping is ambiguous, even with identical display labels.
    seen = set()
    for version_id, job, revision_id, types, subject, point, code, active in accepted:
        if version_id in seen:
            for item in by_version[version_id]:
                objectives.pop(item.item_id, None)
                sources.pop(item.item_id, None)
            continue
        seen.add(version_id)
        # Match the normalization used by generation._eligible_variant_prompt.
        subject = subject.strip().casefold()
        active = active and (job.subject or "").strip().casefold() == subject
        try:
            source = job_variant_source(job)
        except GenerationServiceError:
            continue
        for item in by_version[version_id]:
            # An explicit teacher-approved pair survives curriculum retirement.
            # Its authority comes from the source assignment and accepted version,
            # independently of eligibility for inferred same-objective practice.
            if (
                source is not None
                and (original := by_id.get(source.assignment_item_id))
                and original.assignment_id == source.assignment_id
                and original.class_id == item.class_id
                and original.subject == item.subject
                and original.question_type == item.question_type
            ):
                sources[item.item_id] = original
            if (
                not active
                or item.subject != subject
                or item.question_type not in types
                or item.question_type not in SUBJECT_QUESTION_TYPES.get(subject, ())
            ):
                continue
            objectives[item.item_id] = _Objective(
                item.class_id,
                item.class_name,
                subject,
                revision_id,
                (point or "").strip() or code,
            )
    return objectives, sources


def _location(item: Row) -> dict:
    return {
        "assignment_id": str(item.assignment_id),
        "item_id": str(item.item_id),
        "assignment_title": item.title,
        "position": item.position,
    }


class _Outcome(NamedTuple):
    answer_id: UUID
    decision: ReviewDecision
    ratio: float


def _published_outcomes(
    session: Session, items: list[Row], *, now: datetime
) -> dict[UUID, _Outcome]:
    """A missing entry means this item is not eligible for student feedback."""
    by_id = {item.item_id: item for item in items}
    item_ids = defaultdict(set)
    for item in items:
        if (
            item.publication_id
            and item.status == AttemptStatus.SUBMITTED
            and as_utc(item.published_at) <= now
            and as_utc(item.submitted_at) <= now
        ):
            item_ids[item.attempt_id].add(item.item_id)
    reviewed = _reviewed_answers(session, by_id, item_ids, now=now)
    return {item_id: outcome for (_, item_id), outcome in reviewed.items()}


def _reviewed_answers(
    session: Session, by_id: dict[UUID, Row], item_ids: dict[UUID, set[UUID]], *, now: datetime
) -> dict[tuple[UUID, UUID], _Outcome]:
    tasks = defaultdict(list)
    for task in current_review_tasks(session, attempt_ids=list(item_ids)):
        tasks[task.attempt_answer.attempt_id].append(task)
    outcomes = {}
    for attempt_id, ids in item_ids.items():
        if not fully_reviewed(tasks[attempt_id], ids):
            continue
        for task in tasks[attempt_id]:
            item = by_id[task.attempt_answer.assignment_item_id]
            run = task.grading_run
            decision = final_decision(task)
            if (
                run.grader_version == "grader-unavailable"
                or run.attempt_answer_id != task.attempt_answer_id
                or run.question_version_id != item.version_id
                or decision is None
                or decision.action not in (ReviewAction.CONFIRM, ReviewAction.ADJUST_SCORE)
                or decision.final_score is None
                or as_utc(decision.created_at) > now
            ):
                continue
            score = decision.final_score
            if isfinite(run.max_score) and run.max_score > 0 and 0 <= score <= run.max_score:
                outcomes[attempt_id, item.item_id] = _Outcome(
                    task.attempt_answer_id, decision, score / run.max_score
                )
    return outcomes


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


def _original_grades(
    session: Session,
    items: list[Row],
    outcomes: dict[UUID, _Outcome],
    objectives: dict[UUID, _Objective],
    *,
    tenant_id: UUID,
    student_id: UUID,
    now: datetime,
) -> dict[UUID, tuple[Row, _Outcome]]:
    """Look back only from a currently eligible, published correction.

    The appeal applies to the entire assignment. A corrected question alone
    tells us nothing about whether the first answer to that question was wrong.
    """
    corrected = {
        item.assignment_id: item
        for item in items
        if item.item_id in outcomes and item.item_id in objectives and item.attempt_number > 1
    }
    if not corrected:
        return {}
    chains = defaultdict(list)
    for attempt in session.execute(
        select(
            StudentAttempt.id.label("attempt_id"),
            StudentAttempt.assignment_id,
            StudentAttempt.attempt_number,
            StudentAttempt.started_at,
            StudentAttempt.submitted_at,
            GradePublication.id.label("publication_id"),
            GradePublication.published_at,
            CorrectionAttempt.original_attempt_id,
            ReviewAppeal.status.label("appeal_status"),
        )
        .join(GradePublication, GradePublication.attempt_id == StudentAttempt.id)
        .outerjoin(CorrectionAttempt, CorrectionAttempt.correction_attempt_id == StudentAttempt.id)
        .outerjoin(
            ReviewAppeal,
            and_(
                ReviewAppeal.id == CorrectionAttempt.appeal_id,
                ReviewAppeal.student_id == student_id,
                ReviewAppeal.original_attempt_id == CorrectionAttempt.original_attempt_id,
            ),
        )
        .where(
            StudentAttempt.tenant_id == tenant_id,
            StudentAttempt.student_id == student_id,
            StudentAttempt.assignment_id.in_(corrected),
            StudentAttempt.status == AttemptStatus.SUBMITTED,
            GradePublication.published_at <= now,
        )
        .order_by(StudentAttempt.attempt_number)
    ):
        chains[attempt.assignment_id].append(attempt)

    by_id = {item.item_id: item for item in items if item.assignment_id in corrected}
    expected = defaultdict(set)
    for item in by_id.values():
        expected[item.assignment_id].add(item.item_id)
    originals = {}
    for assignment_id, chain in chains.items():
        latest = corrected[assignment_id]
        if len(chain) != latest.attempt_number or chain[-1].attempt_id != latest.attempt_id:
            continue
        previous = None
        for number, attempt in enumerate(chain, 1):
            if (
                attempt.attempt_number != number
                or attempt.original_attempt_id != (previous.attempt_id if previous else None)
                or (previous and attempt.appeal_status != AppealStatus.APPROVED)
                or not attempt.submitted_at
                or not attempt.started_at <= attempt.submitted_at <= attempt.published_at
                or (previous and previous.published_at > attempt.started_at)
            ):
                break
            previous = attempt
        else:
            originals[chain[0].attempt_id] = chain[0]
    reviewed = _reviewed_answers(
        session,
        by_id,
        {aid: expected[row.assignment_id] for aid, row in originals.items()},
        now=now,
    )
    return {
        item_id: (originals[attempt_id], outcome)
        for (attempt_id, item_id), outcome in reviewed.items()
    }


def _fresh_items(items: list[Row]) -> set[UUID]:
    """An earlier opening, even for an ungraded copy in another class, counts as exposure."""
    first_seen = {}
    keys = {}
    within_assignment = Counter()
    for item in items:
        identity = (item.question_id, item.normalized_prompt_hash)
        keys[item.item_id] = identity
        within_assignment.update((item.assignment_id, key) for key in identity)
        if item.first_opened_at:
            for key in identity:
                first = first_seen.get(key)
                if first is None or item.first_opened_at < first[0]:
                    first_seen[key] = (item.first_opened_at, item.item_id)
                elif item.first_opened_at == first[0]:
                    first_seen[key] = (first[0], None)
    return {
        item.item_id
        for item in items
        if item.fingerprint_version == FINGERPRINT_VERSION
        and all(
            within_assignment[item.assignment_id, key] == 1
            and (key not in first_seen or first_seen[key][1] == item.item_id)
            for key in keys[item.item_id]
        )
    }


class _PracticeSnapshot(NamedTuple):
    now: datetime
    items: list[Row]
    outcomes: dict[UUID, _Outcome]
    objectives: dict[UUID, _Objective]
    sources: dict[UUID, Row]
    events: list[PracticeEvent]
    history: dict[_Objective, list[Work]]
    fresh: set[UUID]


def _load_practice(session: Session, tenant_id: UUID, student_id: UUID) -> _PracticeSnapshot:
    """One authorization, freshness and correction path for practice and offline replay."""
    items = _visible_items(session, tenant_id, student_id)
    now = utc_now()
    outcomes = _published_outcomes(session, items, now=now)
    if not outcomes:
        return _PracticeSnapshot(now, items, {}, {}, {}, [], {}, set())
    objectives, sources = _accepted_links(session, tenant_id, items)
    originals = _original_grades(
        session, items, outcomes, objectives, tenant_id=tenant_id, student_id=student_id, now=now
    )
    fresh = _fresh_items(items)

    def evidence(item: Row, attempt: Row, result: _Outcome) -> PracticeEvent:
        review = result.decision
        return PracticeEvent(
            tenant_id=tenant_id,
            student_id=student_id,
            class_id=item.class_id,
            subject=item.subject,
            objective_revision_id=objectives[item.item_id].revision_id,
            question_version_id=item.version_id,
            assignment_item_id=item.item_id,
            publication_id=attempt.publication_id,
            attempt_answer_id=result.answer_id,
            attempt_number=attempt.attempt_number,
            decision_id=review.id,
            decision_version=review.task_version,
            decision=review.action.value,
            submitted_at=attempt.submitted_at,
            published_at=attempt.published_at,
            reviewed_at=review.created_at,
            event_type="correction_published" if attempt.attempt_number > 1 else "grade_published",
            score_ratio=result.ratio,
        )

    history = defaultdict(list)
    snapshot = []
    for item in items:
        objective = objectives.get(item.item_id)
        outcome = outcomes.get(item.item_id)
        if objective is None or outcome is None:
            continue
        current = evidence(item, item, outcome)
        snapshot.append(current)
        original = originals.get(item.item_id)
        if item.attempt_number > 1 and original is None:
            continue
        first = evidence(item, *original) if original else current
        opened = as_utc(item.first_opened_at)
        if (
            opened <= first.submitted_at <= first.reviewed_at <= first.published_at
            and current.submitted_at <= current.reviewed_at <= current.published_at
        ):
            history[objective].append(
                Work(
                    item.assignment_id, opened, first, current, item.item_id in fresh, item.position
                )
            )

    return _PracticeSnapshot(now, items, outcomes, objectives, sources, snapshot, history, fresh)


def practice_history(
    session: Session, *, tenant_id: UUID, student_id: UUID
) -> tuple[datetime, tuple[Work, ...]]:
    """Expose only verified work, never labels or assignment metadata, to offline replay."""
    snapshot = _load_practice(session, tenant_id, student_id)
    return snapshot.now, tuple(work for group in snapshot.history.values() for work in group)


def _key(item: Row) -> tuple[UUID, str, UUID]:
    return item.class_id, item.subject, item.version_id


class _Plan(NamedTuple):
    loop: FollowUp
    step: NextStep
    target: Row | None

    def includes(self, item_id: UUID) -> bool:
        return any(w and w.first.assignment_item_id == item_id for w in self.loop.stages.values())

    def can_recommend(self, item: Row, target: dict | None) -> bool:
        """Don't direct students back to the same miss while awaiting independent evidence."""
        if not self.includes(item.item_id):
            return True
        # A ranked formal assignment sends the student to its target. A link
        # back to the right feedback cannot make a different assignment fit.
        if target is not None:
            return self.target is not None and str(self.target.item_id) == target["item_id"]
        if self.step.action == "review_feedback":
            focus = self.loop.stages[self.step.focus]
            return focus is not None and focus.first.assignment_item_id == item.item_id
        return self.step.action == "review"


def _follow_up_plans(
    snapshot: _PracticeSnapshot,
    loops: dict[_Objective, FollowUp],
    mastery: dict[_Objective, Mastery],
) -> dict[_Objective, _Plan]:
    targets = defaultdict(list)
    pending = set()
    now = snapshot.now
    for item in snapshot.items:
        key = snapshot.objectives.get(item.item_id)
        loop = loops.get(key)
        if not loop or loop.complete or item.item_id not in snapshot.fresh:
            continue
        opened = as_utc(item.started_at) if item.started_at else now
        if (
            opened > now
            or not loop.after_feedback(item.assignment_id, opened)
            or (loop.due_at and opened < loop.due_at)
        ):
            continue
        if _can_submit(item):
            targets[key].append(item)
        elif (
            item.attempt_number == 1
            and item.status == AttemptStatus.SUBMITTED
            and item.publication_id is None
            and item.submitted_at
            and opened <= as_utc(item.submitted_at) <= now
        ):
            # Only acknowledge a submission. Never inspect or expose an unpublished score.
            pending.add(key)

    plans = {}
    for key, loop in loops.items():
        target = min(targets[key], key=lambda row: (row.due_at, row.item_id), default=None)
        step = next_step(
            loop,
            now=now,
            review_due=mastery[key].review_due,
            has_target=target is not None,
            pending=key in pending,
        )
        plans[key] = _Plan(loop, step, target)
    return plans


def _follow_up_summary(plan: _Plan, by_id: dict[UUID, Row], now: datetime) -> dict:
    loop, step, target = plan

    def result(work: Work) -> dict:
        return _location(by_id[work.first.assignment_item_id]) | {
            "full_score": work.full,
            "correction": work.correction,
        }

    retest = None
    if loop.retest and loop.new_question:
        retest = result(loop.retest) | {
            "interval_days": (loop.retest.opened_at - loop.new_question.feedback_at).days,
        }
    return {
        "version": FOLLOW_UP_VERSION,
        "source": _location(by_id[loop.source.first.assignment_item_id]),
        "correction": loop.source.correction,
        "new_question": result(loop.new_question) if loop.new_question else None,
        "retest": retest,
        "retest_in_days": days_until(loop.due_at, now) if loop.due_at else None,
        "target": _location(target) if target else None,
        "next_step": asdict(step),
    }


def _select_targets(ranked, objectives, blocked, variants, repeats, alternatives, plans) -> dict:
    """Reserve direct follow-ups before any fallback, serving each version only once."""
    targets = {}
    used = set()
    for kind, candidates in (
        ("variant", variants),
        ("repeat", repeats),
        ("objective", alternatives),
    ):
        for group in candidates.values():
            group.sort(key=lambda row: (row.due_at, row.item_id), reverse=True)
        for _, item in ranked:
            if item.item_id in targets:
                continue
            if kind == "objective" and item.version_id in blocked:
                continue
            key = objectives.get(item.item_id) if kind == "objective" else _key(item)
            group = candidates.get(key)
            while group:
                candidate = group.pop()
                if candidate.version_id not in used:
                    used.add(candidate.version_id)
                    targets[item.item_id] = candidate, kind
                    break

    # Keep formal assignments allocated before applying a preference. Taking
    # another class's only target would turn its row into an allowed self-check.
    result = {}
    for item_id, (candidate, kind) in targets.items():
        plan = plans.get(objectives.get(item_id))
        if kind == "objective" and plan and plan.target and plan.includes(item_id):
            preferred = plan.target
            if preferred.version_id == candidate.version_id or preferred.version_id not in used:
                used.remove(candidate.version_id)
                used.add(preferred.version_id)
                candidate = preferred
        result[item_id] = _location(candidate) | {"kind": kind}
    return result


class _Recommendation(NamedTuple):
    item: Row
    count: int
    target: dict | None

    @property
    def can_check(self) -> bool:
        return self.target is None and _supports_self_check(
            self.item.question_type, self.item.policy_version
        )

    @property
    def actionable(self) -> bool:
        return self.target is not None or self.can_check


def _practice_ranks(
    actionable: list[_Recommendation],
    objectives: dict[UUID, _Objective],
    superseded: set[UUID],
    plans: dict[_Objective, _Plan],
) -> dict[UUID, int]:
    """Annotate the authorized list without reordering it or changing eligibility."""
    ranks = {}
    covered = set()
    versions = set()
    for allow_same_objective in (False, True):
        for item, _, target in actionable:
            # Formal targets are already unique. A source question may also
            # occur in several classes, so reserve it only when selected.
            if item.item_id in superseded or item.version_id in versions:
                continue
            objective = objectives.get(item.item_id)
            if objective in plans and not plans[objective].can_recommend(item, target):
                continue
            group = item.class_id, item.subject, objective.revision_id if objective else None
            if not allow_same_objective and group in covered:
                continue
            ranks[item.item_id] = len(ranks) + 1
            versions.add(item.version_id)
            covered.add(group)
            if len(ranks) == PRACTICE_LIMIT:
                return ranks
    return ranks


def _practice_reason(state: Mastery | None, count: int) -> str:
    if state and state.review_due:
        return "due"
    if state and state.level == "weak":
        return "weak"
    return "repeated" if count > 1 else "retry"


def _recommendations(
    session: Session,
    items: list[Row],
    scores: dict[UUID, float],
    objectives: dict[UUID, _Objective],
    sources: dict[UUID, Row],
    mastery: dict[_Objective, Mastery],
    missed_retests: set[UUID],
    superseded: set[UUID],
    plans: dict[_Objective, _Plan],
) -> list[dict]:
    blocked = set()
    mistakes = {}
    variants = defaultdict(list)
    repeats = defaultdict(list)
    alternatives = defaultdict(list)
    for item in items:
        key = _key(item)
        source = sources.get(item.item_id)
        objective = objectives.get(item.item_id)
        origin = None
        if source and source.item_id in scores:
            origin = _key(source)
        if item.item_id not in scores:
            # Self-check protection spans all enrolled classes, even if the active
            # assignment cannot be submitted now or its result is still pending.
            blocked.add(item.version_id)
            if _can_submit(item):
                repeats[key].append(item)
                if origin:
                    variants[origin].append(item)
                if objective:
                    alternatives[objective].append(item)
        elif scores[item.item_id] == 1:
            mistakes.pop(key, None)
            if origin:
                mistakes.pop(origin, None)
        else:
            count = mistakes[key][0] + 1 if key in mistakes else 1
            mistakes[key] = (count, item)

    def priority(entry):
        count, item = entry
        state = mastery.get(objectives.get(item.item_id))
        return (
            item.item_id in missed_retests,
            state.priority if state else (False, 0),
            count,
            item.submitted_at,
            -item.position,
        )

    ranked = sorted(mistakes.values(), key=priority, reverse=True)
    targets = _select_targets(ranked, objectives, blocked, variants, repeats, alternatives, plans)
    actionable, read_only = [], []
    for count, item in ranked:
        if item.question_type not in SUBJECT_QUESTION_TYPES.get(item.subject, ()):
            continue
        target = targets.get(item.item_id)
        if target is None and item.version_id in blocked:
            continue
        recommendation = _Recommendation(item, count, target)
        if recommendation.actionable:
            actionable.append(recommendation)
        elif len(read_only) < ITEM_LIMIT:
            read_only.append(recommendation)
        if len(actionable) == ITEM_LIMIT:
            break
    result = (actionable + read_only)[:ITEM_LIMIT]
    if not result:
        return []

    content = {
        version.id: version
        for version in session.execute(
            select(
                QuestionVersion.id,
                QuestionVersion.prompt,
                QuestionVersion.reading_material,
            ).where(QuestionVersion.id.in_([item.version_id for item, _, _ in result]))
        )
    }
    ranks = _practice_ranks(actionable, objectives, superseded, plans)
    rows = []
    for recommendation in result:
        item, count, target = recommendation
        objective = objectives.get(item.item_id)
        state = mastery.get(objective)
        rank = ranks.get(item.item_id)
        rows.append(
            _location(item)
            | {
                "subject": item.subject,
                "question_type": item.question_type,
                "prompt": content[item.version_id].prompt,
                "reading_material": content[item.version_id].reading_material,
                "can_check": recommendation.can_check,
                "can_check_math": item.question_type == "M2" and item.policy_version == "2",
                "miss_count": count,
                "knowledge_point": objective.knowledge_point if objective else None,
                "review_due": state.review_due if state else False,
                "practice_rank": rank,
                "practice_reason": _practice_reason(state, count) if rank is not None else None,
                "target": target,
            }
        )
    return rows


def get_practice(session: Session, *, tenant_id: UUID, student_id: UUID) -> dict[str, list[dict]]:
    snapshot = _load_practice(session, tenant_id, student_id)
    if not snapshot.outcomes:
        return {"items": [], "mastery": []}
    states = replay_mastery(
        snapshot.events, tenant_id=tenant_id, student_id=student_id, as_of=snapshot.now
    )
    labels = {(o.class_id, o.subject, o.revision_id): o for o in snapshot.objectives.values()}
    mastery = {labels[key]: state for key, state in states.items()}
    loops = {}
    superseded = set()
    for key, rows in snapshot.history.items():
        loop, retired = replay_follow_up(rows)
        if loop:
            loops[key] = loop
        superseded.update(retired)
    plans = _follow_up_plans(snapshot, loops, mastery)
    by_id = {item.item_id: item for item in snapshot.items}
    misses = {
        key: loop.retest.first.assignment_item_id
        for key, loop in loops.items()
        if loop.retest and loop.retest.current.score_ratio < 1
    }

    def priority(pair):
        key, state = pair
        due = key in loops and loops[key].due_at is not None and loops[key].due_at <= snapshot.now
        return key in misses, due, state.priority

    scores = {key: outcome.ratio for key, outcome in snapshot.outcomes.items()}
    return {
        "items": _recommendations(
            session,
            snapshot.items,
            scores,
            snapshot.objectives,
            snapshot.sources,
            mastery,
            set(misses.values()),
            superseded,
            plans,
        ),
        "mastery": [
            {
                "class_name": key.class_name,
                "subject": key.subject,
                "knowledge_point": key.knowledge_point,
                "review_due": state.review_due,
                **asdict(state),
                **(
                    {"follow_up": _follow_up_summary(plans[key], by_id, snapshot.now)}
                    if key in plans
                    else {}
                ),
            }
            for key, state in sorted(mastery.items(), key=priority, reverse=True)
        ],
    }


def get_practice_items(session: Session, *, tenant_id: UUID, student_id: UUID) -> list[dict]:
    """Use precisely the same projection for self-check authorization as the student GET."""
    return get_practice(session, tenant_id=tenant_id, student_id=student_id)["items"]
