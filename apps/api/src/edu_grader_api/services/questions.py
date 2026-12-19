from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from hashlib import sha256
from typing import Protocol
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import append_audit_event
from ..models import (
    ExternalContentReference,
    GradingPolicy,
    Question,
    QuestionMediaAsset,
    QuestionTestCase,
    QuestionTestCaseRun,
    QuestionTestRun,
    QuestionVersion,
    TestRunStatus,
    VersionStatus,
    utc_now,
)
from ..policies import POLICY_SCHEMAS, validate_new_question_policy, validate_policy
from .m1_probes import M1_TEXT_LIMIT, m1_probes
from .question_content import (
    QUESTION_CONTENT_SCHEMA_VERSION,
    QuestionContentValidationError,
    legacy_projection,
    legacy_question_content,
    validate_question_content,
)

_WHITESPACE = re.compile(r"\s+")
_TERMINAL_PUNCTUATION = re.compile(r"[.!?。！？]+$")
_UNSET = object()


class QuestionVersionAccessError(PermissionError):
    """Raised when an actor is not allowed to modify a question version."""


class QuestionVersionStateError(ValueError):
    """Raised when an operation is invalid for the version lifecycle state."""


class PublishConflict(QuestionVersionStateError):
    """Raised when a draft does not satisfy the publication gate."""


class QuestionPolicyValidationError(ValueError):
    """Raised when a question rule does not conform to its policy schema."""

    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("question rule is invalid")
        self.errors = errors


@dataclass(frozen=True)
class GradeResult:
    decision: str
    score: float
    evidence: dict[str, object]
    grader_version: str


class GraderClient(Protocol):
    def grade(
        self,
        question_type: str,
        rule_json: dict[str, object],
        answer_json: dict[str, object],
        *,
        policy_version: str | None = None,
    ) -> GradeResult: ...


def create_question(
    session: Session,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    title: str,
    prompt: str,
    question_type: str,
    policy_version: str,
    rule_json: dict[str, object],
    reading_material: str | None = None,
    content_json: Mapping[str, object] | None = None,
) -> QuestionVersion:
    """Create a tenant question and its first mutable version."""

    errors = validate_new_question_policy(question_type, policy_version)
    if not errors:
        errors = validate_policy(question_type, policy_version, rule_json)
    if errors:
        raise QuestionPolicyValidationError(errors)

    policy = session.scalar(
        select(GradingPolicy).where(
            GradingPolicy.question_type == question_type,
            GradingPolicy.policy_version == policy_version,
            GradingPolicy.retired_at.is_(None),
        )
    )
    if policy is None:
        policy = GradingPolicy(
            question_type=question_type,
            policy_version=policy_version,
            json_schema=dict(POLICY_SCHEMAS[(question_type, policy_version)]),
        )
        session.add(policy)
        session.flush()

    question = Question(tenant_id=tenant_id, created_by_user_id=actor_user_id, title=title)
    session.add(question)
    session.flush()
    content = _synchronized_content(prompt, reading_material, content_json)
    version = QuestionVersion(
        question_id=question.id,
        version_number=1,
        status=VersionStatus.DRAFT,
        prompt=prompt,
        reading_material=reading_material,
        content_schema_version=QUESTION_CONTENT_SCHEMA_VERSION,
        content_json=content,
        question_type=question_type,
        grading_policy_id=policy.id,
        rule_json=rule_json,
        created_by_user_id=actor_user_id,
    )
    session.add(version)
    append_audit_event(
        session,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        event_type="question.created",
        target_type="question",
        target_id=question.id,
        metadata={"version_number": 1},
    )
    return version


def create_successor_draft(
    session: Session,
    published_version: QuestionVersion,
    *,
    actor_user_id: UUID,
) -> QuestionVersion:
    """Copy a published version into the next immutable-history draft."""

    _require_author(session, published_version, actor_user_id)
    if published_version.status is not VersionStatus.PUBLISHED:
        raise QuestionVersionStateError("only published versions can have a successor draft")

    latest_version_number = session.scalar(
        select(func.max(QuestionVersion.version_number)).where(
            QuestionVersion.question_id == published_version.question_id
        )
    )
    successor = QuestionVersion(
        question_id=published_version.question_id,
        version_number=(latest_version_number or 0) + 1,
        status=VersionStatus.DRAFT,
        prompt=published_version.prompt,
        reading_material=published_version.reading_material,
        content_schema_version=published_version.content_schema_version,
        content_json=deepcopy(published_version.content_json),
        question_type=published_version.question_type,
        grading_policy_id=published_version.grading_policy_id,
        rule_json=published_version.rule_json.copy(),
        created_by_user_id=actor_user_id,
    )
    session.add(successor)
    session.flush()
    copy_question_content_snapshot(session, published_version, successor)
    for test_case in published_version.test_cases:
        session.add(
            QuestionTestCase(
                question_version_id=successor.id,
                category=test_case.category,
                answer_json=test_case.answer_json.copy(),
                expected_decision=test_case.expected_decision,
                expected_score=test_case.expected_score,
                expected_evidence_json=test_case.expected_evidence_json.copy(),
            )
        )
    return successor


def lock_draft_for_edit(session: Session, draft: QuestionVersion, *, actor_user_id: UUID) -> None:
    """Serialize both question edits and child test-case writes against publication."""
    _require_author(session, draft, actor_user_id)
    session.flush()
    session.refresh(draft, attribute_names=["status"], with_for_update=True)
    if draft.status is not VersionStatus.DRAFT:
        raise QuestionVersionStateError("only draft versions can be edited")


def update_draft(
    session: Session,
    draft: QuestionVersion,
    *,
    actor_user_id: UUID,
    prompt: str,
    rule_json: dict[str, object] | None = None,
    reading_material: str | None | object = _UNSET,
    content_json: Mapping[str, object] | None = None,
) -> None:
    """Update mutable draft content without allowing history rewrites."""

    lock_draft_for_edit(session, draft, actor_user_id=actor_user_id)
    new_reading_material = (
        draft.reading_material if reading_material is _UNSET else reading_material
    )
    if new_reading_material is not None and not isinstance(new_reading_material, str):
        raise QuestionContentValidationError("question_content_invalid")
    content = _synchronized_content(
        prompt,
        new_reading_material,
        content_json,
        existing_content=draft.content_json,
    )
    changed_fields = ["prompt", "content"]
    if rule_json is not None:
        policy = session.get(GradingPolicy, draft.grading_policy_id)
        if policy is None:
            raise QuestionVersionStateError("grading policy is unavailable")
        errors = validate_policy(policy.question_type, policy.policy_version, rule_json)
        if errors:
            raise QuestionPolicyValidationError(errors)
        draft.rule_json = rule_json
        changed_fields.append("rule")
    draft.prompt = prompt
    draft.reading_material = new_reading_material
    draft.content_schema_version = QUESTION_CONTENT_SCHEMA_VERSION
    draft.content_json = content
    session.add(draft)
    question = session.get(Question, draft.question_id)
    if question is not None:
        append_audit_event(
            session,
            tenant_id=question.tenant_id,
            actor_user_id=actor_user_id,
            event_type="question.rule_changed",
            target_type="question_version",
            target_id=draft.id,
            metadata={"version_number": draft.version_number, "changed_fields": changed_fields},
        )


def _test_inputs(
    session: Session, draft: QuestionVersion
) -> tuple[list[QuestionTestCase], str, str]:
    """Read the complete test contract while the caller holds the version row lock."""
    policy_version = session.scalar(
        select(GradingPolicy.policy_version).where(GradingPolicy.id == draft.grading_policy_id)
    )
    if policy_version is None:
        raise QuestionVersionStateError("grading policy is unavailable")
    cases = list(
        session.scalars(
            select(QuestionTestCase)
            .where(QuestionTestCase.question_version_id == draft.id)
            .order_by(QuestionTestCase.category)
            .execution_options(populate_existing=True)
        )
    )
    inputs = {
        "prompt": draft.prompt,
        "reading_material": draft.reading_material,
        "content_schema_version": draft.content_schema_version,
        "content": draft.content_json,
        "media": sorted(
            (asset.position, asset.content_hash, asset.alt_text) for asset in draft.media_assets
        ),
        "sources": sorted(
            (source.provider, source.external_id, source.source_version, source.content_hash)
            for source in draft.external_content_references
        ),
        "question_type": draft.question_type,
        "policy_id": str(draft.grading_policy_id),
        "policy_version": policy_version,
        "rule": draft.rule_json,
        "required_categories": sorted(
            _required_test_categories(draft.question_type, policy_version)
        ),
        "cases": [
            {
                "id": str(case.id),
                "category": case.category,
                "answer": case.answer_json,
                "decision": case.expected_decision,
                "score": case.expected_score,
                "evidence": case.expected_evidence_json,
            }
            for case in cases
        ],
    }
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return cases, policy_version, digest


def run_question_tests(
    session: Session,
    draft: QuestionVersion,
    *,
    trigger: str,
    grader_client: GraderClient,
    actor_user_id: UUID | None = None,
) -> QuestionTestRun:
    """Run every version-bound test case and persist an auditable result."""

    if actor_user_id is not None:
        _require_author(session, draft, actor_user_id)
    session.flush()
    session.refresh(draft, with_for_update=True)
    if draft.status is not VersionStatus.DRAFT:
        raise QuestionVersionStateError("only draft versions can run tests")

    test_cases, policy_version, digest = _test_inputs(session, draft)
    test_run = QuestionTestRun(
        question_version_id=draft.id,
        input_digest=digest,
        grader_version="not-run",
        trigger=trigger,
        status=TestRunStatus.FAILED,
    )
    session.add(test_run)
    session.flush()
    grader_error = False
    for test_case in test_cases:
        try:
            result = grader_client.grade(
                draft.question_type,
                draft.rule_json,
                test_case.answer_json,
                policy_version=policy_version,
            )
        except Exception as error:  # Grader failures must remain visible in run history.
            grader_error = True
            session.add(
                QuestionTestCaseRun(
                    question_test_run_id=test_run.id,
                    question_test_case_id=test_case.id,
                    decision="grading_error",
                    score=0,
                    evidence_json={},
                    passed=False,
                    error_detail=str(error),
                )
            )
            continue

        test_run.grader_version = result.grader_version
        passed = (
            result.decision == test_case.expected_decision
            and result.score == test_case.expected_score
            and result.evidence == test_case.expected_evidence_json
        )
        session.add(
            QuestionTestCaseRun(
                question_test_run_id=test_run.id,
                question_test_case_id=test_case.id,
                decision=result.decision,
                score=result.score,
                evidence_json=result.evidence,
                passed=passed,
            )
        )

    session.flush()
    case_runs = list(test_run.case_runs)
    missing_categories = _required_test_categories(draft.question_type, policy_version) - {
        test_case.category for test_case in test_cases
    }
    if grader_error:
        test_run.status = TestRunStatus.GRADING_ERROR
        test_run.failure_summary = "the grader failed for one or more test cases"
    elif missing_categories:
        test_run.status = TestRunStatus.FAILED
        test_run.failure_summary = (
            f"missing required test categories: {', '.join(sorted(missing_categories))}"
        )
    elif not case_runs or not all(case_run.passed for case_run in case_runs):
        test_run.status = TestRunStatus.FAILED
        test_run.failure_summary = "one or more test cases did not match their expectation"
    else:
        test_run.status = TestRunStatus.PASSED
    test_run.finished_at = utc_now()
    session.add(test_run)
    question = session.get(Question, draft.question_id)
    if question is not None:
        append_audit_event(
            session,
            tenant_id=question.tenant_id,
            actor_user_id=actor_user_id or draft.created_by_user_id,
            event_type="question.test_run",
            target_type="question_version",
            target_id=draft.id,
            metadata={"test_run_id": str(test_run.id), "status": test_run.status.value},
        )
    return test_run


def preview_question_test_answer(
    session: Session,
    draft: QuestionVersion,
    *,
    actor_user_id: UUID,
    answer_json: dict[str, object],
    grader_client: GraderClient,
) -> GradeResult:
    """Grade one author-provided test answer without persisting a test case or run."""

    _require_author(session, draft, actor_user_id)
    if draft.status is not VersionStatus.DRAFT:
        raise QuestionVersionStateError("only draft versions can preview test answers")
    policy = session.get(GradingPolicy, draft.grading_policy_id)
    if policy is None:
        raise QuestionVersionStateError("grading policy is unavailable")
    return grader_client.grade(
        draft.question_type,
        draft.rule_json,
        answer_json,
        policy_version=policy.policy_version,
    )


def suggested_question_test_cases(
    session: Session,
    draft: QuestionVersion,
    *,
    actor_user_id: UUID,
) -> list[dict[str, object]]:
    """Return editable test-answer candidates without saving test cases."""

    _require_author(session, draft, actor_user_id)
    if draft.status is not VersionStatus.DRAFT:
        raise QuestionVersionStateError("only draft versions can load test templates")
    if draft.question_type == "M1":
        return _m1_test_templates(draft.rule_json)
    if draft.question_type == "E1":
        answer = _first_rule_text(draft.rule_json, "accepted_answers", "answer")
        return _text_test_templates(
            answer, incorrect=_unmatched_text(draft.rule_json, "accepted_answers")
        )
    if draft.question_type == "E2":
        answer = _first_rule_text(draft.rule_json, "accepted_forms", "form")
        return _text_test_templates(
            answer, incorrect=_unmatched_text(draft.rule_json, "accepted_forms")
        )
    if draft.question_type == "E3":
        answer = _first_rule_text(draft.rule_json, "accepted_answers", "I write a sentence.")
        return _text_test_templates(answer) + [_text_test_template("grammar_feedback", answer)]
    if draft.question_type == "E4":
        answer = _e4_evidence_text(draft.rule_json)
        return _text_test_templates(answer, incorrect=_e4_incorrect_answer(answer)) + [
            _text_test_template("needs_review", answer)
        ]
    raise QuestionVersionStateError("test templates are unavailable for this question type")


def _m1_test_templates(rule: dict[str, object]) -> list[dict[str, object]]:
    if validate_policy("M1", "1", rule):
        raise QuestionVersionStateError("invalid numeric grading rule")
    tolerance = rule.get("tolerance", 0)
    try:
        probes = {probe.name: probe.text for probe in m1_probes(rule["expected"], tolerance)}
        expected = Decimal(probes["expected_answer"])
        limit = Decimal(str(tolerance))
        incorrect = Decimal(probes["below_tolerance_boundary"])
        boundary = Decimal(probes["upper_tolerance_boundary"])
        # The Grader subtracts under Decimal's default precision. A very large tolerance
        # can round the outside probe back inside the accepted interval.
        if abs(incorrect - expected) <= limit or abs(boundary - expected) > limit:
            raise ValueError("ambiguous numeric boundary")
        correct_text = format(expected, "f")
        incorrect_text = format(incorrect, "f")
        boundary_text = format(boundary, "f")
        if limit == 0:
            boundary_text += "0" if "." in boundary_text else ".0"
        if any(len(text) > M1_TEXT_LIMIT for text in (correct_text, incorrect_text, boundary_text)):
            raise ValueError("numeric answer exceeds the Grader limit")
    except (DecimalException, ValueError) as error:
        raise QuestionVersionStateError(
            "unable to construct safe numeric test templates"
        ) from error
    return _text_test_templates(correct_text, incorrect=incorrect_text, boundary=boundary_text)


def _text_test_templates(
    answer: str, *, incorrect: str | None = None, boundary: str | None = None
) -> list[dict[str, object]]:
    return [
        _text_test_template("correct", answer),
        _text_test_template("incorrect", incorrect if incorrect is not None else f"not {answer}"),
        _text_test_template("empty", ""),
        _text_test_template("boundary", boundary if boundary is not None else f" {answer}. "),
    ]


def _text_test_template(category: str, text: str) -> dict[str, object]:
    return {"category": category, "answer": {"format": "text-v1", "text": text}}


def _first_rule_text(rule_json: dict[str, object], key: str, fallback: str) -> str:
    values = rule_json.get(key)
    if isinstance(values, list):
        for value in values:
            if isinstance(value, str) and value.strip():
                return value.strip()
    return fallback


def _e4_evidence_text(rule_json: dict[str, object]) -> str:
    points = rule_json.get("scoring_points")
    evidence_phrases: list[str] = []
    if isinstance(points, list):
        for point in points:
            if not isinstance(point, dict):
                continue
            phrase = _first_rule_text(point, "evidence_phrases", "")
            if phrase:
                subject = point.get("subject")
                evidence_phrases.append(f"{subject}: {phrase}." if subject else phrase)
    if evidence_phrases:
        return "\n".join(evidence_phrases)
    return "evidence"


def _e4_incorrect_answer(evidence_phrase: str) -> str:
    """Return a compact answer guaranteed not to contain the scoring evidence phrase."""

    normalized_phrase = unicodedata.normalize("NFKC", evidence_phrase).casefold()
    for candidate in "xqzjkvbw":
        if candidate not in normalized_phrase:
            return candidate
    for codepoint in range(0xE000, 0xF900):
        candidate = chr(codepoint)
        if candidate not in normalized_phrase:
            return candidate
    raise QuestionVersionStateError("unable to create an E4 incorrect test template")


def _unmatched_text(rule_json: dict[str, object], key: str) -> str:
    accepted = {
        _normalize_english_template_text(value, rule_json)
        for value in rule_json.get(key, [])
        if isinstance(value, str)
    }
    for candidate in "xqzjkvbw":
        if candidate not in accepted:
            return candidate
    return _e4_incorrect_answer("".join(accepted))


def _normalize_english_template_text(value: str, rule_json: dict[str, object]) -> str:
    settings = rule_json.get("normalization")
    normalization = settings if isinstance(settings, dict) else {}
    normalized = unicodedata.normalize("NFKC", value).strip()
    if normalization.get("collapse_whitespace", True) is not False:
        normalized = _WHITESPACE.sub(" ", normalized)
    if normalization.get("ignore_terminal_punctuation", True) is not False:
        normalized = _TERMINAL_PUNCTUATION.sub("", normalized).rstrip()
    if normalization.get("ignore_case", True) is not False:
        normalized = normalized.casefold()
    return normalized


def publish_question_version(
    session: Session,
    draft: QuestionVersion,
    *,
    actor_user_id: UUID,
) -> QuestionVersion:
    """Publish only the current draft after a complete passing test run."""

    _require_author(session, draft, actor_user_id)
    session.flush()
    session.refresh(draft, with_for_update=True)
    if draft.status is not VersionStatus.DRAFT:
        raise PublishConflict("only draft versions can be published")
    if any(
        not source.allow_persist or not source.allow_student_display
        for source in draft.external_content_references
    ):
        raise PublishConflict("external content license does not permit publication")

    latest_run = session.scalar(
        select(QuestionTestRun)
        .where(QuestionTestRun.question_version_id == draft.id)
        .order_by(QuestionTestRun.started_at.desc(), QuestionTestRun.id.desc())
        .execution_options(populate_existing=True)
        .limit(1)
    )
    if latest_run is None or latest_run.status is not TestRunStatus.PASSED:
        raise PublishConflict("a complete passing test run is required before publishing")
    _, _, digest = _test_inputs(session, draft)
    if latest_run.input_digest != digest:
        raise PublishConflict("rerun tests on the current draft and test cases before publishing")

    draft.status = VersionStatus.PUBLISHED
    draft.published_by_user_id = actor_user_id
    draft.published_at = utc_now()
    question = session.get(Question, draft.question_id)
    if question is not None:
        append_audit_event(
            session,
            tenant_id=question.tenant_id,
            actor_user_id=actor_user_id,
            event_type="question.published",
            target_type="question_version",
            target_id=draft.id,
            metadata={"version_number": draft.version_number, "test_run_id": str(latest_run.id)},
        )
    session.add(draft)
    return draft


def _required_test_categories(question_type: str, policy_version: str | None = None) -> set[str]:
    required = {"correct", "incorrect", "empty", "boundary"}
    if question_type == "M2":
        required.add("invalid_ast")
        if policy_version == "2":
            required.update({"invalid_mathjson", "resource_limit"})
    if question_type == "E3":
        required.add("grammar_feedback")
    if question_type == "E4":
        required.add("needs_review")
    return required


def _require_author(session: Session, version: QuestionVersion, actor_user_id: UUID) -> None:
    author_id = session.scalar(
        select(Question.created_by_user_id).where(Question.id == version.question_id)
    )
    if author_id != actor_user_id:
        raise QuestionVersionAccessError("only the original author can edit this question")


def _synchronized_content(
    prompt: str,
    reading_material: str | None,
    content_json: Mapping[str, object] | None,
    *,
    existing_content: Mapping[str, object] | None = None,
) -> dict[str, object]:
    if content_json is None:
        if existing_content is not None:
            content = deepcopy(validate_question_content(existing_content))
            legacy_content = legacy_question_content(prompt, reading_material)
            content["stem"] = legacy_content["stem"]
            content["reading_material"] = legacy_content["reading_material"]
            return content
        return legacy_question_content(prompt, reading_material)
    content = validate_question_content(content_json)
    if legacy_projection(content) != (prompt, reading_material):
        raise QuestionContentValidationError("question_content_legacy_mismatch")
    return content


def copy_question_content_snapshot(
    session: Session,
    source: QuestionVersion,
    target: QuestionVersion,
) -> None:
    """Copy snapshot child records so a successor never shares mutable rows."""
    target.content_schema_version = source.content_schema_version
    target.content_json = deepcopy(source.content_json)
    for asset in source.media_assets:
        session.add(
            QuestionMediaAsset(
                question_version_id=target.id,
                kind=asset.kind,
                storage_key=asset.storage_key,
                mime_type=asset.mime_type,
                byte_size=asset.byte_size,
                content_hash=asset.content_hash,
                alt_text=asset.alt_text,
                position=asset.position,
            )
        )
    for reference in source.external_content_references:
        session.add(
            ExternalContentReference(
                question_version_id=target.id,
                provider=reference.provider,
                external_id=reference.external_id,
                source_version=reference.source_version,
                content_hash=reference.content_hash,
                license_code=reference.license_code,
                license_snapshot_json=deepcopy(reference.license_snapshot_json),
                tenant_scope_id=reference.tenant_scope_id,
                allow_persist=reference.allow_persist,
                allow_student_display=reference.allow_student_display,
                allow_ai_processing=reference.allow_ai_processing,
                allow_redistribution=reference.allow_redistribution,
                contract_expires_at=reference.contract_expires_at,
            )
        )
