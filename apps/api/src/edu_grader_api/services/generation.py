from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from edu_generator.contracts import (
    GeneratedCandidate,
    GenerationPlanItem,
    GenerationRequest,
    ProviderFailure,
)
from edu_generator.prompt_templates import PromptTemplate, resolve_prompt_template
from edu_generator.providers import GenerationProvider
from edu_generator.variants import VARIANT_SCHEMA_VERSION, variant_constraint
from edu_grader_processor_policy import (
    ProcessorPolicyError,
    assert_deidentified_payload,
    assert_deidentified_text,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    AssignmentStatus,
    CurriculumActivityType,
    CurriculumObjectiveRevision,
    CurriculumProfileStatus,
    CurriculumRevisionStatus,
    GeneratedQuestionDraft,
    GeneratedQuestionDraftRevision,
    GenerationAttempt,
    GenerationJob,
    GenerationJobStatus,
    Question,
    QuestionVersion,
    Role,
    User,
    utc_now,
)
from ..policies import validate_policy
from ..services.generation_default_governance import (
    GenerationDefaultGovernanceError,
    resolve_active_default,
)
from ..services.generation_governance import (
    GenerationGovernanceError,
    assert_generation_configured_components_allowed,
    assert_generation_pipeline_allowed,
)
from .assignment_results import teacher_assignment_results
from .assignments import SUBJECT_QUESTION_TYPES, AssignmentAccessError, get_teacher_assignment
from .question_fingerprints import fingerprint_prompt


class GenerationServiceError(ValueError):
    """Stable service-layer error safe for API responses and audit metadata."""


GENERATION_POLICY_CATALOG_VERSION = "2026.07"
GENERATION_PROMPT_VERSION = "generator-v1"
_DIFFICULTY_BAND_FRACTIONS = {"foundation": 0.2, "standard": 0.5, "stretch": 0.8}
# Provider-authored estimates within five percentage points remain aligned to the plan target.
_TARGET_DIFFICULTY_TOLERANCE = 0.05
_WHITESPACE = re.compile(r"\s+")
_TERMINAL_PUNCTUATION = re.compile(r"[.!?。！？]+$")
_AVOID_PROMPT_SCAN_LIMIT = 20
_AVOID_PROMPT_LIMIT = 8
_AVOID_PROMPT_MAX_LENGTH = 1_200


class _GenerationPlanSourceItem(Protocol):
    question_type: Literal["M1", "M2", "E1", "E2", "E3", "E4"]
    difficulty_band: Literal["foundation", "standard", "stretch"]


class VariantSource(BaseModel):
    """Local references only. The generator never receives this object."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    assignment_id: UUID
    assignment_item_id: UUID


def job_variant_source(job: GenerationJob) -> VariantSource | None:
    if "variant_source" not in job.distribution_json:
        return None
    try:
        return VariantSource.model_validate(job.distribution_json["variant_source"])
    except ValidationError as exc:
        raise GenerationServiceError("variant_source_not_found") from exc


class GenerationJobRequest(BaseModel):
    """Bounded, de-identified teacher request for candidate generation."""

    model_config = ConfigDict(extra="forbid")

    curriculum_objective_revision_id: UUID
    items: list[GenerationPlanItem] = Field(min_length=1, max_length=20)
    requested_count: int = Field(ge=1, le=20)
    idempotency_key: str = Field(min_length=1, max_length=128)
    teacher_constraint: str | None = Field(default=None, max_length=1_000)
    variant_source: VariantSource | None = None

    def model_post_init(self, __context: object, /) -> None:
        try:
            assert_deidentified_payload(self.model_dump(mode="json"))
        except ValueError as exc:
            raise ValueError("generation requests must be de-identified") from exc


def derive_generation_plan(
    revision: CurriculumObjectiveRevision,
    items: Sequence[_GenerationPlanSourceItem],
) -> list[GenerationPlanItem]:
    return [
        GenerationPlanItem(
            question_type=item.question_type,
            difficulty_band=item.difficulty_band,
            target_difficulty=round(
                revision.difficulty_min
                + (revision.difficulty_max - revision.difficulty_min)
                * _DIFFICULTY_BAND_FRACTIONS[item.difficulty_band],
                4,
            ),
        )
        for item in items
    ]


@dataclass(frozen=True, slots=True)
class GenerationJobSnapshot:
    """Server-owned generation metadata persisted with a job."""

    grade: str
    subject: str
    policy_catalog_version: str
    prompt_version: str
    curriculum_profile_id: UUID | None = None
    provider_name: str = "unknown"
    model_version: str = "unknown"
    prompt_template_fingerprint: str = "unknown"

    @classmethod
    def from_job(cls, job: GenerationJob) -> GenerationJobSnapshot:
        return cls(
            grade=job.grade or "unspecified",
            subject=job.subject or "unspecified",
            policy_catalog_version=job.policy_version or "unknown",
            prompt_version=job.prompt_version or "unknown",
            curriculum_profile_id=job.curriculum_profile_id,
            provider_name=job.provider_name or "unknown",
            model_version=job.model_version or "unknown",
            prompt_template_fingerprint=job.prompt_template_fingerprint or "unknown",
        )


def create_or_get_job(
    session: Session,
    *,
    request: GenerationJobRequest,
    actor: User,
    snapshot: GenerationJobSnapshot | None = None,
) -> GenerationJob:
    """Create a tenant-scoped job or safely replay its exact idempotency key."""

    if actor.role not in {Role.TEACHER, Role.ADMIN}:
        raise GenerationServiceError("only teachers and administrators can generate candidates")
    if request.variant_source is not None and actor.role is not Role.TEACHER:
        raise GenerationServiceError("variant_source_not_found")
    request_digest = _request_digest(request)
    existing = session.scalar(
        select(GenerationJob).where(
            GenerationJob.tenant_id == actor.tenant_id,
            GenerationJob.idempotency_key == request.idempotency_key,
        )
    )
    if existing is not None:
        if existing.teacher_user_id != actor.id or existing.request_digest != request_digest:
            raise GenerationServiceError("idempotency key belongs to another generation request")
        return existing

    revision = session.get(CurriculumObjectiveRevision, request.curriculum_objective_revision_id)
    if revision is None:
        raise GenerationServiceError("curriculum objective revision was not found")
    if (
        revision.status is not CurriculumRevisionStatus.ACTIVE
        or revision.objective.status is not CurriculumProfileStatus.ACTIVE
        or revision.objective.profile.status is not CurriculumProfileStatus.ACTIVE
    ):
        raise GenerationServiceError("curriculum objective revision must be active")
    question_types = [item.question_type for item in request.items]
    allowed_by_objective = set(question_types).issubset(revision.allowed_question_types)
    if request.variant_source is not None and (
        revision.activity_type is not CurriculumActivityType.SCORED_QUESTION
        or not allowed_by_objective
    ):
        raise GenerationServiceError("variant_source_incompatible")
    if not allowed_by_objective:
        raise GenerationServiceError("requested question types are not allowed by the objective")
    if len(request.items) != request.requested_count:
        raise GenerationServiceError("generation_distribution_invalid")
    active_snapshot = snapshot or _snapshot_from_active_revision(session, revision)
    resolved_profile_id = active_snapshot.curriculum_profile_id or revision.objective.profile_id
    try:
        assert_generation_configured_components_allowed(
            session,
            tenant_id=actor.tenant_id,
            curriculum_profile_id=str(resolved_profile_id),
            prompt_version=active_snapshot.prompt_version,
            provider_name=active_snapshot.provider_name,
            model_version=active_snapshot.model_version,
        )
    except GenerationGovernanceError as exc:
        raise GenerationServiceError(str(exc)) from exc
    try:
        resolve_prompt_template(active_snapshot.prompt_version, question_types)
    except ValueError as exc:
        raise GenerationServiceError("prompt template is not available for this request") from exc

    job = GenerationJob(
        tenant_id=actor.tenant_id,
        teacher_user_id=actor.id,
        curriculum_profile_id=revision.objective.profile_id,
        curriculum_objective_revision_id=revision.id,
        grade=active_snapshot.grade,
        subject=active_snapshot.subject,
        distribution_json=request.model_dump(
            mode="json", include={"items", "variant_source"}, exclude_none=True
        ),
        requested_count=request.requested_count,
        status=GenerationJobStatus.QUEUED,
        idempotency_key=request.idempotency_key,
        policy_version=active_snapshot.policy_catalog_version,
        provider_name=active_snapshot.provider_name,
        model_version=active_snapshot.model_version,
        prompt_version=active_snapshot.prompt_version,
        prompt_template_fingerprint=active_snapshot.prompt_template_fingerprint,
        request_digest=request_digest,
    )
    session.add(job)
    session.flush()
    return job


def _snapshot_from_active_revision(
    session: Session, revision: CurriculumObjectiveRevision
) -> GenerationJobSnapshot:
    grade_mapping = revision.objective.grade_mapping
    if grade_mapping is None:
        raise GenerationServiceError("curriculum objective revision requires a grade mapping")
    try:
        default = resolve_active_default(session)
    except GenerationDefaultGovernanceError as exc:
        raise GenerationServiceError(exc.code) from exc
    return GenerationJobSnapshot(
        grade=grade_mapping.internal_level,
        subject=revision.objective.subject,
        policy_catalog_version=GENERATION_POLICY_CATALOG_VERSION,
        prompt_version=default.prompt_version,
        curriculum_profile_id=revision.objective.profile_id,
        provider_name=default.provider_name,
        model_version=default.model_version,
        prompt_template_fingerprint=default.prompt_template_fingerprint,
    )


def snapshot_for_new_generation(
    session: Session, revision: CurriculumObjectiveRevision
) -> GenerationJobSnapshot:
    """Resolve the governed snapshot a new job must validate before quota use."""

    return _snapshot_from_active_revision(session, revision)


def snapshot_for_regeneration(session: Session, job: GenerationJob) -> GenerationJobSnapshot:
    """Preserve an existing governed snapshot, or safely upgrade legacy jobs."""

    snapshot = GenerationJobSnapshot.from_job(job)
    if all(
        value != "unknown"
        for value in (
            snapshot.provider_name,
            snapshot.model_version,
            snapshot.prompt_template_fingerprint,
        )
    ):
        return snapshot
    revision = session.get(CurriculumObjectiveRevision, job.curriculum_objective_revision_id)
    if revision is None:
        raise GenerationServiceError("curriculum objective revision was not found")
    return _snapshot_from_active_revision(session, revision)


def assert_generation_snapshot_prompt_current(
    snapshot: GenerationJobSnapshot, items: Sequence[GenerationPlanItem]
) -> PromptTemplate:
    """Reject a persisted snapshot whose Prompt no longer resolves identically."""

    try:
        template = resolve_prompt_template(
            snapshot.prompt_version, [item.question_type for item in items]
        )
    except ValueError as exc:
        raise GenerationServiceError("prompt_template_unavailable") from exc
    if template.fingerprint != snapshot.prompt_template_fingerprint:
        raise GenerationServiceError("prompt_template_changed")
    return template


def run_generation_job(
    session: Session,
    *,
    job: GenerationJob,
    provider: GenerationProvider,
    teacher_constraint: str | None = None,
    max_attempts: int = 2,
) -> GenerationJob:
    """Run a bounded generation attempt without publishing any question version."""

    if max_attempts < 1 or max_attempts > 2:
        raise ValueError("generation retries must be between one and two attempts")
    if job.status is GenerationJobStatus.CANCELLED or job.cancel_requested_at is not None:
        job.status = GenerationJobStatus.CANCELLED
        job.finished_at = utc_now()
        session.flush()
        return job
    if job.status in {GenerationJobStatus.READY_FOR_REVIEW, GenerationJobStatus.PARTIALLY_FAILED}:
        return job

    try:
        assert_generation_pipeline_allowed(
            session,
            tenant_id=job.tenant_id,
            curriculum_profile_id=str(job.curriculum_profile_id)
            if job.curriculum_profile_id
            else None,
            prompt_version=job.prompt_version or "unknown",
            provider_name=str(getattr(provider, "provider_name", "unknown")),
            model_version=str(getattr(provider, "model_version", "unknown")),
        )
    except GenerationGovernanceError as exc:
        job.status = GenerationJobStatus.FAILED
        job.failure_code = exc.failure_code
        job.failed_count = max(job.requested_count - job.succeeded_count, 0)
        job.finished_at = utc_now()
        session.flush()
        return job

    request = _provider_request(session, job, teacher_constraint=teacher_constraint)
    source_prompt = request.avoid_prompts[0] if request.variant else None
    try:
        template = assert_generation_snapshot_prompt_current(
            GenerationJobSnapshot.from_job(job), request.items
        )
    except GenerationServiceError as exc:
        job.status = GenerationJobStatus.FAILED
        job.failure_code = str(exc)
        job.failed_count = max(job.requested_count - job.succeeded_count, 0)
        job.finished_at = utc_now()
        session.flush()
        return job
    job.status = GenerationJobStatus.GENERATING
    job.started_at = job.started_at or utc_now()
    session.flush()

    for attempt_number in range(len(job.attempts) + 1, max_attempts + 1):
        attempt = GenerationAttempt(
            job_id=job.id,
            attempt_number=attempt_number,
            provider_name=str(getattr(provider, "provider_name", "unknown")),
            model_version=str(getattr(provider, "model_version", "unknown")),
            prompt_version=job.prompt_version or "unknown",
            status="running",
            request_summary=_request_summary(
                request, requested_count=job.requested_count, template=template
            ),
        )
        job.attempts.append(attempt)
        session.flush()
        started_at = utc_now()
        try:
            result = provider.generate(request)
        except ProviderFailure as exc:
            _finish_attempt(attempt, status="failed", failure_code=exc.code, started_at=started_at)
            job.failure_code = exc.code
            session.flush()
            if exc.retryable and attempt_number < max_attempts:
                continue
            break

        if job.cancel_requested_at is None:
            session.expire(job)
            session.refresh(job)
        if result.provider_name != job.provider_name or result.model_version != job.model_version:
            _finish_attempt(
                attempt,
                status="failed",
                failure_code="generation_provider_snapshot_mismatch",
                started_at=started_at,
            )
            job.failure_code = "generation_provider_snapshot_mismatch"
            session.flush()
            break
        attempt.provider_name = result.provider_name
        attempt.model_version = result.model_version
        attempt.response_summary = {"candidate_count": len(result.candidates)}
        if job.cancel_requested_at is not None:
            _finish_attempt(attempt, status="cancelled", failure_code=None, started_at=started_at)
            job.status = GenerationJobStatus.CANCELLED
            job.finished_at = utc_now()
            session.flush()
            return job
        _finish_attempt(attempt, status="succeeded", failure_code=None, started_at=started_at)
        job.status = GenerationJobStatus.VALIDATING
        generated, candidate_rejections = _persist_valid_candidates(
            session,
            job=job,
            attempt=attempt,
            candidates=result.candidates,
            source_prompt=source_prompt,
        )
        attempt.response_summary = {
            "candidate_count": len(result.candidates),
            "candidate_rejections": candidate_rejections,
        }
        job.succeeded_count += generated
        if result.candidates and generated == 0:
            job.failure_code = "candidate_validation_failed"
        session.flush()
        break

    job.failed_count = max(job.requested_count - job.succeeded_count, 0)
    job.finished_at = utc_now()
    if job.cancel_requested_at is not None:
        job.status = GenerationJobStatus.CANCELLED
    elif job.succeeded_count == job.requested_count:
        job.status = GenerationJobStatus.READY_FOR_REVIEW
    elif job.succeeded_count:
        job.status = GenerationJobStatus.PARTIALLY_FAILED
    else:
        job.status = GenerationJobStatus.FAILED
    session.flush()
    return job


def cancel_generation_job(session: Session, *, job: GenerationJob) -> GenerationJob:
    if job.status in {GenerationJobStatus.READY_FOR_REVIEW, GenerationJobStatus.PARTIALLY_FAILED}:
        raise GenerationServiceError("a completed generation job cannot be cancelled")
    job.cancel_requested_at = utc_now()
    if job.status is GenerationJobStatus.QUEUED:
        job.status = GenerationJobStatus.CANCELLED
        job.finished_at = job.cancel_requested_at
    session.flush()
    return job


def _eligible_variant_prompt(
    session: Session,
    *,
    job: GenerationJob,
    source: VariantSource,
    revision: CurriculumObjectiveRevision,
    items: list[GenerationPlanItem],
) -> str:
    actor = session.get(User, job.teacher_user_id)
    if actor is None or actor.role is not Role.TEACHER or actor.tenant_id != job.tenant_id:
        raise GenerationServiceError("variant_source_not_found")
    try:
        assignment = get_teacher_assignment(
            session,
            tenant_id=job.tenant_id,
            teacher_id=actor.id,
            assignment_id=source.assignment_id,
        )
    except AssignmentAccessError as exc:
        raise GenerationServiceError("variant_source_not_found") from exc
    if assignment.status is not AssignmentStatus.PUBLISHED:
        raise GenerationServiceError("variant_source_not_found")
    results = teacher_assignment_results(session, assignment)
    item = next(
        (row for row in results.items if row.assignment_item_id == source.assignment_item_id),
        None,
    )
    if item is None or not session.scalar(
        select(Question.id)
        .join(QuestionVersion, QuestionVersion.question_id == Question.id)
        .where(QuestionVersion.id == item.question_version_id, Question.tenant_id == job.tenant_id)
    ):
        raise GenerationServiceError("variant_source_not_found")
    if not item.incorrect_count:
        raise GenerationServiceError("variant_source_not_eligible")
    if (
        item.question_type not in {"M1", "M2", "E1", "E4"}
        or any(plan.question_type != item.question_type for plan in items)
        or item.question_type not in SUBJECT_QUESTION_TYPES.get(assignment.subject, ())
        or revision.objective.subject.strip().casefold() != assignment.subject
    ):
        raise GenerationServiceError("variant_source_incompatible")
    prompt = item.prompt.strip()
    if not prompt or len(prompt) > _AVOID_PROMPT_MAX_LENGTH:
        raise GenerationServiceError("variant_source_unsafe")
    try:
        assert_deidentified_text(prompt)
    except ProcessorPolicyError as exc:
        raise GenerationServiceError("variant_source_unsafe") from exc
    return prompt


def _provider_request(
    session: Session, job: GenerationJob, *, teacher_constraint: str | None
) -> GenerationRequest:
    if teacher_constraint is not None:
        try:
            assert_deidentified_text(teacher_constraint)
        except ProcessorPolicyError as exc:
            raise GenerationServiceError("teacher_constraint_contains_pii") from exc
    items = _generation_plan_items(job)
    revision = session.get(CurriculumObjectiveRevision, job.curriculum_objective_revision_id)
    if revision is None:
        raise GenerationServiceError("generation job objective revision was not found")
    source = job_variant_source(job)
    if source is None:
        avoid_prompts = _recent_pending_avoid_prompts(session, job=job)
    else:
        prompt = _eligible_variant_prompt(
            session, job=job, source=source, revision=revision, items=items
        )
        try:
            teacher_constraint = variant_constraint(items[0].question_type, teacher_constraint)
        except ValueError as exc:
            raise GenerationServiceError("variant_source_incompatible") from exc
        avoid_prompts = _recent_pending_avoid_prompts(session, job=job, source_prompt=prompt)
    return GenerationRequest(
        objective_revision_id=job.curriculum_objective_revision_id,
        objective_text=revision.text,
        knowledge_point=revision.objective.knowledge_point,
        difficulty_min=revision.difficulty_min,
        difficulty_max=revision.difficulty_max,
        grade=job.grade or "unspecified",
        subject=job.subject or "unspecified",
        items=items,
        requested_count=job.requested_count,
        policy_version=job.policy_version or "unknown",
        prompt_version=job.prompt_version or "unknown",
        teacher_constraint=teacher_constraint,
        avoid_prompts=avoid_prompts,
        variant=source is not None,
    )


def _recent_pending_avoid_prompts(
    session: Session, *, job: GenerationJob, source_prompt: str | None = None
) -> list[str]:
    query = (
        select(GeneratedQuestionDraftRevision.candidate_json)
        .join(
            GeneratedQuestionDraft,
            GeneratedQuestionDraft.current_revision_id == GeneratedQuestionDraftRevision.id,
        )
        .join(GenerationJob, GenerationJob.id == GeneratedQuestionDraft.job_id)
        .where(
            GeneratedQuestionDraftRevision.generated_question_draft_id == GeneratedQuestionDraft.id,
            GenerationJob.tenant_id == job.tenant_id,
            GenerationJob.curriculum_objective_revision_id == job.curriculum_objective_revision_id,
            GeneratedQuestionDraft.job_id != job.id,
            GeneratedQuestionDraft.teacher_state == "pending_review",
        )
        .order_by(GeneratedQuestionDraft.created_at.desc(), GeneratedQuestionDraft.id.desc())
        .limit(_AVOID_PROMPT_SCAN_LIMIT)
    )
    avoid_prompts: list[str] = []
    seen_hashes: set[str] = set()
    if source_prompt:
        query = query.where(GenerationJob.teacher_user_id == job.teacher_user_id)
        avoid_prompts.append(source_prompt)
        seen_hashes.add(fingerprint_prompt(source_prompt).normalized_hash)
    for candidate_json in session.scalars(query):
        prompt = candidate_json.get("prompt") if isinstance(candidate_json, dict) else None
        if not isinstance(prompt, str):
            continue
        trimmed = prompt.strip()[:_AVOID_PROMPT_MAX_LENGTH]
        if not trimmed:
            continue
        try:
            assert_deidentified_text(trimmed)
        except ProcessorPolicyError:
            continue
        normalized_hash = fingerprint_prompt(trimmed).normalized_hash
        if normalized_hash in seen_hashes:
            continue
        seen_hashes.add(normalized_hash)
        avoid_prompts.append(trimmed)
        if len(avoid_prompts) == _AVOID_PROMPT_LIMIT:
            break
    return avoid_prompts


def generation_plan_item_for_ordinal(job: GenerationJob, ordinal: int) -> GenerationPlanItem:
    items = _generation_plan_items(job)
    if ordinal < 1 or ordinal > len(items):
        raise GenerationServiceError("generation job plan ordinal is invalid")
    return items[ordinal - 1]


def _generation_plan_items(job: GenerationJob) -> list[GenerationPlanItem]:
    raw_items = job.distribution_json.get("items")
    if not isinstance(raw_items, list):
        raise GenerationServiceError("generation job plan is invalid")
    try:
        items = [GenerationPlanItem.model_validate(item) for item in raw_items]
    except ValidationError as exc:
        raise GenerationServiceError("generation job plan is invalid") from exc
    if len(items) != job.requested_count:
        raise GenerationServiceError("generation job plan is invalid")
    return items


def _persist_valid_candidates(
    session: Session,
    *,
    job: GenerationJob,
    attempt: GenerationAttempt,
    candidates: list[GeneratedCandidate],
    source_prompt: str | None = None,
) -> tuple[int, list[dict[str, int | str]]]:
    valid_count = 0
    candidate_rejections: list[dict[str, int | str]] = []
    plan_items = _generation_plan_items(job)
    source_hash = fingerprint_prompt(source_prompt).normalized_hash if source_prompt else None
    for ordinal, candidate in enumerate(candidates, start=1):
        candidate = _canonicalize_generated_e1_candidate(candidate)
        plan_item = plan_items[ordinal - 1] if ordinal <= len(plan_items) else None
        rejection_code = _candidate_rejection_code(
            candidate=candidate,
            plan_item=plan_item,
            job=job,
        )
        if source_hash and fingerprint_prompt(candidate.prompt).normalized_hash == source_hash:
            rejection_code = "variant_source_duplicate"
        if rejection_code is not None:
            rejection: dict[str, int | str] = {"ordinal": ordinal, "code": rejection_code}
            if rejection_code == "policy_rule_invalid":
                policy_errors = validate_policy(
                    candidate.question_type, candidate.policy_version, candidate.rule_json
                )
                if policy_errors:
                    rejection["rule_path"] = policy_errors[0]["path"]
                    rejection["rule_keyword"] = _policy_error_keyword(policy_errors[0]["message"])
            candidate_rejections.append(rejection)
            continue
        content = candidate.model_dump(mode="json")
        draft = GeneratedQuestionDraft(
            job_id=job.id,
            generation_attempt_id=attempt.id,
            ordinal=ordinal,
            content_hash=_content_hash(content),
            candidate_json=content,
            teacher_state="pending_review",
        )
        job.drafts.append(draft)
        attempt.drafts.append(draft)
        session.flush()
        session.add(
            GeneratedQuestionDraftRevision(
                id=draft.current_revision_id,
                generated_question_draft_id=draft.id,
                revision_number=1,
                candidate_json=content,
                content_hash=draft.content_hash,
            )
        )
        valid_count += 1
    return valid_count, candidate_rejections


def _canonicalize_generated_e1_candidate(candidate: GeneratedCandidate) -> GeneratedCandidate:
    """Remove model-output duplicates according to the E1 Grader's normalization rules."""

    if candidate.question_type != "E1" or candidate.policy_version != "2":
        return candidate
    accepted_answers = candidate.rule_json.get("accepted_answers")
    normalization = candidate.rule_json.get("normalization")
    if not isinstance(accepted_answers, list) or not all(
        isinstance(answer, str) for answer in accepted_answers
    ):
        return candidate
    settings = normalization if isinstance(normalization, dict) else {}
    canonical_answers: list[str] = []
    seen: set[str] = set()
    for answer in accepted_answers:
        normalized = _normalize_e1_answer(answer, settings)
        if normalized in seen:
            continue
        seen.add(normalized)
        canonical_answers.append(answer)
    if canonical_answers == accepted_answers:
        return candidate
    return candidate.model_copy(
        update={
            "rule_json": {**candidate.rule_json, "accepted_answers": canonical_answers},
        }
    )


def _normalize_e1_answer(answer: str, normalization: dict[str, object]) -> str:
    """Match the platform Grader's E1@2 answer normalization contract."""

    normalized = unicodedata.normalize("NFKC", answer).strip()
    if normalization.get("collapse_whitespace", True) is not False:
        normalized = _WHITESPACE.sub(" ", normalized)
    if normalization.get("ignore_terminal_punctuation", True) is not False:
        normalized = _TERMINAL_PUNCTUATION.sub("", normalized).rstrip()
    if normalization.get("ignore_case", True) is not False:
        normalized = normalized.casefold()
    return normalized


def _candidate_rejection_code(
    *,
    candidate: GeneratedCandidate,
    plan_item: GenerationPlanItem | None,
    job: GenerationJob,
) -> str | None:
    if plan_item is None:
        return "unexpected_candidate_ordinal"
    if candidate.objective_revision_id != job.curriculum_objective_revision_id:
        return "objective_revision_mismatch"
    if candidate.question_type != plan_item.question_type:
        return "question_type_mismatch"
    difficulty_delta = abs(
        Decimal(str(candidate.difficulty)) - Decimal(str(plan_item.target_difficulty))
    )
    if difficulty_delta > Decimal(str(_TARGET_DIFFICULTY_TOLERANCE)):
        return "difficulty_out_of_tolerance"
    if (
        "variant_source" in job.distribution_json
        and candidate.question_type == "E4"
        and candidate.policy_version != "3"
    ):
        return "policy_rule_invalid"
    if validate_policy(candidate.question_type, candidate.policy_version, candidate.rule_json):
        return "policy_rule_invalid"
    return None


def _policy_error_keyword(message: str) -> str:
    """Return an allowlisted schema keyword without retaining candidate values."""

    if "required property" in message:
        return "required"
    if "Additional properties" in message:
        return "additionalProperties"
    if "is not of type" in message:
        return "type"
    return "schema"


def _request_digest(request: GenerationJobRequest) -> str:
    content = request.model_dump(mode="json", exclude={"idempotency_key"})
    # Preserve legacy digests, including the explicit null teacher_constraint.
    if request.variant_source is None:
        content.pop("variant_source")
    return _content_hash(content)


def _request_summary(
    request: GenerationRequest, *, requested_count: int, template: PromptTemplate
) -> dict[str, object]:
    return {
        "objective_revision_id": str(request.objective_revision_id),
        "grade": request.grade,
        "subject": request.subject,
        "question_types": [item.question_type for item in request.items],
        "policy_version": request.policy_version,
        "prompt_version": request.prompt_version,
        "prompt_template": {
            "version": template.version,
            "schema_version": template.schema_version,
            "profile_scope": template.profile_scope,
            "allowed_question_types": sorted(template.allowed_question_types),
            "fingerprint": template.fingerprint,
        },
        "requested_count": requested_count,
        **({"variant_schema_version": VARIANT_SCHEMA_VERSION} if request.variant else {}),
        "avoid_prompt_count": len(request.avoid_prompts),
        "avoid_prompt_max_length": _AVOID_PROMPT_MAX_LENGTH,
    }


def _content_hash(content: object) -> str:
    serialized = json.dumps(content, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def _finish_attempt(
    attempt: GenerationAttempt,
    *,
    status: str,
    failure_code: str | None,
    started_at: datetime,
) -> None:
    finished_at = utc_now()
    attempt.status = status
    attempt.failure_code = failure_code
    attempt.finished_at = finished_at
    attempt.duration_ms = max(int((finished_at - started_at).total_seconds() * 1_000), 0)
