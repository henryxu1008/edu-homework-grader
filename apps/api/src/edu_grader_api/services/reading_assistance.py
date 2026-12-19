"""Read-only teacher evidence. An empty risk list does not imply a correct answer."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ..models import ExternalContentReference, ReviewTask, ReviewTaskStatus, utc_now
from .grader import HttpGraderClient


def is_open_reading_task(task: ReviewTask) -> bool:
    run = task.grading_run
    return (
        task.status is ReviewTaskStatus.OPEN
        and task.active_key == "open"
        and task.superseded_by_task_id is None
        and run.question_version.question_type == "E4"
        and run.policy_version == "3"
        and run.decision == "needs_review"
        and run.requires_review
        and run.max_score == 1
    )


def sources_allow_assistance(session: Session, task: ReviewTask) -> bool:
    """Publication grants display rights only. Every cited source must permit AI use."""
    source = ExternalContentReference
    denied = exists().where(
        source.question_version_id == task.grading_run.question_version_id,
        or_(
            source.tenant_scope_id != task.attempt_answer.attempt.tenant_id,
            source.allow_ai_processing.is_not(True),
            source.contract_expires_at <= utc_now(),
        ),
    )
    return session.scalar(select(denied)) is False


class _Point(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    code: str = Field(min_length=1, max_length=40)
    reason: Literal[
        "phrase",
        "alternative",
        "supported_paraphrase",
        "cause_phrase",
        "supported_entailment",
        "needs_check",
    ]
    risks: list[
        Literal[
            "entity", "relation", "quantity", "negation", "ownership", "uncertain", "insufficient"
        ]
    ] = Field(max_length=7)

    @model_validator(mode="after")
    def check_risks(self) -> Self:
        if (self.reason == "needs_check") != bool(self.risks) or len(self.risks) != len(
            set(self.risks)
        ):
            raise ValueError("Inconsistent reading evidence")
        return self


class _Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model: Literal["cross-encoder/nli-deberta-v3-small"]
    requires_review: bool
    points: list[_Point] = Field(min_length=1, max_length=2)


class ReadingPointEvidence(_Point):
    subject: str
    evidence: str


class ReadingAssistance(_Evidence):
    task_id: str
    version: int
    points: list[ReadingPointEvidence]


def reading_assistance(
    grader: HttpGraderClient, *, task_id: str, version: int, rule: dict, answer: dict
) -> ReadingAssistance:
    result = _Evidence.model_validate(grader.reading_assistance(rule, answer))
    by_code = {p.code: p for p in result.points}
    if not result.requires_review or len(by_code) != len(result.points):
        raise ValueError("Invalid review result")
    points = []
    for source in rule["scoring_points"]:
        # Bind each signal exactly once. Never display processor-provided evidence text.
        point = by_code.pop(source["id"].strip())
        points.append(
            ReadingPointEvidence(
                **point.model_dump(),
                subject=source["subject"],
                evidence=source["evidence_phrases"][0],
            )
        )
    if by_code:
        raise ValueError("Unknown evidence point")
    return ReadingAssistance(
        **result.model_dump(exclude={"points"}), points=points, task_id=task_id, version=version
    )
