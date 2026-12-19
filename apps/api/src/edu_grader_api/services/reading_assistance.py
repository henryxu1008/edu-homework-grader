"""Strictly bound, transient teacher guidance. Never a GradeResult or ReviewDecision."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models import ReviewTask, ReviewTaskStatus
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


class _Point(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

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
    score: float | None
    max_score: float


class _Advice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    model: Literal["cross-encoder/nli-deberta-v3-small"]
    suggested_score: float | None
    max_score: float = Field(ge=1, le=1)
    requires_review: bool
    points: list[_Point] = Field(min_length=1, max_length=2)


class ReadingPointAdvice(_Point):
    subject: str
    evidence: str


class ReadingAssistance(_Advice):
    task_id: str
    version: int
    points: list[ReadingPointAdvice]


def reading_assistance(
    grader: HttpGraderClient, *, task_id: str, version: int, rule: dict, answer: dict
) -> ReadingAssistance:
    result = _Advice.model_validate(grader.reading_assistance(rule, answer))
    by_code = {p.code: p for p in result.points}
    if not result.requires_review or len(by_code) != len(result.points):
        raise ValueError("Invalid review result")
    points = []
    for source in rule["scoring_points"]:
        # Bind each signal exactly once. Never display processor-provided evidence text.
        point = by_code.pop(source["id"].strip())
        withheld = point.reason == "needs_check"
        if (
            point.max_score != source["score"]
            or point.score != (None if withheld else point.max_score)
            or bool(point.risks) != withheld
            or len(point.risks) != len(set(point.risks))
        ):
            raise ValueError("Inconsistent point recommendation")
        points.append(
            ReadingPointAdvice(
                **point.model_dump(),
                subject=source["subject"],
                evidence=source["evidence_phrases"][0],
            )
        )
    expected = None if any(p.score is None for p in points) else result.max_score
    if by_code or result.suggested_score != expected:
        raise ValueError("Inconsistent review total")
    return ReadingAssistance(
        **result.model_dump(exclude={"points"}), points=points, task_id=task_id, version=version
    )
