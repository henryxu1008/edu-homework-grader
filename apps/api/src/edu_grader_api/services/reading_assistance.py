"""Read-only teacher evidence. An empty risk list does not imply a correct answer."""

import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ..models import ExternalContentReference, ReviewTask, ReviewTaskStatus, VersionStatus, utc_now
from .grader import HttpGraderClient, reading_assistance_payload


def is_open_reading_task(task: ReviewTask) -> bool:
    run = task.grading_run
    return (
        task.status is ReviewTaskStatus.OPEN
        and task.active_key == "open"
        and task.superseded_by_task_id is None
        and run.question_version.status is VersionStatus.PUBLISHED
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


def has_reading_material(task: ReviewTask) -> bool:
    """Keep manual review available for missing or restricted historical text."""
    run = task.grading_run
    version = run.question_version
    try:
        reading_assistance_payload(
            run.rule_snapshot_json,
            run.answer_snapshot_json,
            version.prompt,
            version.reading_material,
        )
    except (AttributeError, TypeError, ValueError):
        return False
    return True


# The processor segments English sentences. Reject obvious joins independently
# without treating titles, initials and times like "a.m." as reliable boundaries.
_SENTENCE_BREAK = re.compile(r"""([.?!。！？])["'’”»)]*\s+["'‘“«(]*[A-Z]""")
_ABBREVIATION = re.compile(
    r"\b(?:[a-z]|mr|mrs|ms|dr|prof|sr|jr|st|vs|etc|fig|no|dept|inc|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.$",
    re.IGNORECASE,
)


def _crosses_sentences(source: str) -> bool:
    return any(
        match[1] != "." or not _ABBREVIATION.search(source[: match.start() + 1])
        for match in _SENTENCE_BREAK.finditer(source)
    )


class _Span(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    start: int = Field(ge=0, lt=20_000)
    end: int = Field(gt=0, le=20_000)

    def extract(self, material: str, source: Self) -> str:
        if not source.start <= self.start < self.end <= source.end <= len(material):
            raise ValueError("Invalid reading span")
        if any(re.fullmatch(r"\w\w", material[i - 1 : i + 1]) for i in (self.start, self.end)):
            raise ValueError("Partial word in reading span")
        text = material[self.start : self.end]
        if not text.strip():
            raise ValueError("Empty reading span")
        return text


class ReadingContext[T](BaseModel):
    """The processor supplies offsets. Only the Core API can supply the excerpts."""

    model_config = ConfigDict(extra="forbid", strict=True)

    focus: Literal["cause", "purpose", "sequence", "place", "quantity", "comparison", "detail"]
    source: T | None
    anchor: T | None
    subject: T | None
    action: T | None
    object: T | None
    time: T | None
    condition: T | None
    cause: T | None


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
            "entity",
            "relation",
            "quantity",
            "negation",
            "ownership",
            "uncertain",
            "insufficient",
            "source",
            "context",
            "role",
        ]
    ] = Field(max_length=10)

    @model_validator(mode="after")
    def check_risks(self) -> Self:
        if (self.reason == "needs_check") != bool(self.risks) or len(self.risks) != len(
            set(self.risks)
        ):
            raise ValueError("Inconsistent reading evidence")
        return self


class _ProcessorPoint(_Point):
    context: ReadingContext[_Span]

    def excerpts(self, material: str, phrase: str) -> ReadingContext[str]:
        source, anchor = self.context.source, self.context.anchor
        spans = {
            name: getattr(self.context, name)
            for name in ReadingContext.model_fields
            if name != "focus"
        }
        if source is None:
            if "source" not in self.risks or any(span is not None for span in spans.values()):
                raise ValueError("Incomplete source attribution")
            return ReadingContext[str](focus=self.context.focus, **spans)
        if anchor is None or "source" in self.risks or source.end - source.start > 2000:
            raise ValueError("Invalid source attribution")
        sentence = source.extract(material, source)
        if _crosses_sentences(sentence):
            raise ValueError("Evidence cannot span multiple sentences")
        # Require the one literal occurrence in the entire original material,
        # keeping offsets in Python code points, not normalized or UTF-16 units.
        pattern = re.compile(
            r"(?<!\w)" + r"\s+".join(re.escape(token) for token in phrase.split()) + r"(?!\w)",
            re.IGNORECASE,
        )
        matches = pattern.finditer(material)
        match = next(matches, None)
        if not match or match.span() != (anchor.start, anchor.end) or next(matches, None):
            raise ValueError("Source anchor is missing or ambiguous")
        return ReadingContext[str](
            focus=self.context.focus,
            **{
                name: span.extract(material, source) if span else None
                for name, span in spans.items()
            },
        )


class _Evidence[T](BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["reading-evidence-v2"]
    model: Literal["cross-encoder/nli-deberta-v3-small"]
    requires_review: bool
    points: list[T] = Field(min_length=1, max_length=2)


class ReadingPointEvidence(_Point):
    subject: str
    evidence: str
    context: ReadingContext[str]


class ReadingAssistance(_Evidence[ReadingPointEvidence]):
    task_id: str
    version: int


def reading_assistance(
    grader: HttpGraderClient,
    *,
    task_id: str,
    version: int,
    rule: dict,
    answer: dict,
    prompt: str,
    reading_material: str,
) -> ReadingAssistance:
    result = _Evidence[_ProcessorPoint].model_validate(
        grader.reading_assistance(rule, answer, prompt=prompt, reading_material=reading_material)
    )
    by_code = {p.code: p for p in result.points}
    if not result.requires_review or len(by_code) != len(result.points):
        raise ValueError("Invalid review result")
    points = []
    for source in rule["scoring_points"]:
        # Bind each signal exactly once. Never display processor-provided evidence text.
        point = by_code.pop(source["id"].strip())
        evidence = source["evidence_phrases"][0]
        points.append(
            ReadingPointEvidence(
                **point.model_dump(exclude={"context"}),
                subject=source["subject"],
                evidence=evidence,
                context=point.excerpts(reading_material, evidence),
            )
        )
    if by_code:
        raise ValueError("Unknown evidence point")
    return ReadingAssistance(
        **result.model_dump(exclude={"points"}), points=points, task_id=task_id, version=version
    )
