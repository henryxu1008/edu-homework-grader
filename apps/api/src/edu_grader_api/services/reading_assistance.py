"""Read-only teacher evidence. An empty risk list does not imply a correct answer."""

import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ..models import ExternalContentReference, ReviewTask, ReviewTaskStatus, VersionStatus, utc_now
from .grader import HttpGraderClient, _text_answer, reading_assistance_payload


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

    def quote(self, text: str) -> str:
        if self.end - self.start > 600:
            raise ValueError("Excessive quotation")
        return self.extract(text, self)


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


_Risk = Literal[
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
_Reason = Literal[
    "phrase",
    "alternative",
    "supported_paraphrase",
    "cause_phrase",
    "supported_entailment",
    "needs_check",
]
_SemanticReason = Literal["semantic_support", "needs_check"]
_Check = Literal["aligned", "conflict", "unknown", "irrelevant"]


class SemanticChecks(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    actor: _Check
    action: _Check
    object: _Check
    relation: _Check
    quantity: _Check


class SemanticEvidence[T](BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["supported", "contradicted", "insufficient"]
    checks: SemanticChecks
    source_quotes: list[T] = Field(max_length=3)
    answer_quote: T | None
    previous_risks: list[_Risk] = Field(max_length=10)

    @model_validator(mode="after")
    def check_support(self) -> Self:
        if len(self.previous_risks) != len(set(self.previous_risks)):
            raise ValueError("Duplicate prior risk")
        if self.status != "insufficient" and (not self.source_quotes or self.answer_quote is None):
            raise ValueError("Missing semantic evidence")
        checks = set(self.checks.model_dump().values())
        if self.status == "supported" and (
            "aligned" not in checks or checks.intersection({"unknown", "conflict"})
        ):
            raise ValueError("Unsupported alignment")
        if self.status == "contradicted" and "conflict" not in checks:
            raise ValueError("Missing conflict")
        return self


class _Point[R](BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    code: str = Field(min_length=1, max_length=40)
    reason: R
    risks: list[_Risk] = Field(max_length=10)

    @model_validator(mode="after")
    def check_risks(self) -> Self:
        if (self.reason == "needs_check") != bool(self.risks) or len(self.risks) != len(
            set(self.risks)
        ):
            raise ValueError("Inconsistent reading evidence")
        return self


class _ProcessorReadingPoint[R](_Point[R]):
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


_ProcessorPoint = _ProcessorReadingPoint[_Reason]


class _SemanticProcessorPoint(_ProcessorReadingPoint[_SemanticReason]):
    semantic: SemanticEvidence[_Span]

    @model_validator(mode="after")
    def check_revision(self) -> Self:
        previous, current = set(self.semantic.previous_risks), set(self.risks)
        unlocated = self.context.source is None
        if ("source" in previous) != unlocated or (unlocated and not previous <= current):
            raise ValueError("Inconsistent source risks")
        if self.semantic.status == "supported":
            # Converted quantities can expose a conflict absent from v2. Such a
            # warning can only add protection. It cannot replace any prior risk.
            if not current <= previous and current != previous | {"quantity"}:
                raise ValueError("Unexpected new risks")
        else:
            required = "context" if self.semantic.status == "contradicted" else "insufficient"
            if not previous <= current or required not in current:
                raise ValueError("Missing review risks")

        quotes = self.semantic.source_quotes
        if any(a.end > b.start for a, b in zip(quotes, quotes[1:])):
            raise ValueError("Unordered or overlapping quotations")
        anchor = self.context.anchor
        if (
            anchor
            and self.semantic.status != "insufficient"
            and not any(q.start <= anchor.start and q.end >= anchor.end for q in quotes)
        ):
            raise ValueError("Quotations do not cover the evidence")
        return self

    def quotations(self, material: str, answer: str) -> SemanticEvidence[str]:
        # Unlike the single source sentence, quotes may establish a relation
        # across several sentences. All offsets are checked against snapshots.
        semantic = self.semantic
        return SemanticEvidence[str](
            status=semantic.status,
            checks=semantic.checks,
            source_quotes=[q.quote(material) for q in semantic.source_quotes],
            answer_quote=semantic.answer_quote.quote(answer) if semantic.answer_quote else None,
            previous_risks=semantic.previous_risks,
        )


_V2 = Literal["reading-evidence-v2"]
_V3 = Literal["reading-evidence-v3"]


class _Evidence[V, T](BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: V
    model: Literal["cross-encoder/nli-deberta-v3-small"]
    requires_review: bool
    points: list[T] = Field(min_length=1, max_length=2)


# Discriminate the entire envelope so a mixed set of v2/v3 points is invalid.
_PROCESSOR = TypeAdapter(
    Annotated[
        _Evidence[_V2, _ProcessorPoint] | _Evidence[_V3, _SemanticProcessorPoint],
        Field(discriminator="schema_version"),
    ]
)


class _TeacherPoint[R](_Point[R]):
    subject: str
    evidence: str
    context: ReadingContext[str]


class ReadingPointEvidence(_TeacherPoint[_Reason]):
    pass


class SemanticReadingPointEvidence(_TeacherPoint[_SemanticReason]):
    semantic: SemanticEvidence[str]


class ReadingAssistance(_Evidence[_V2, ReadingPointEvidence]):
    task_id: str
    version: int


class SemanticReadingAssistance(_Evidence[_V3, SemanticReadingPointEvidence]):
    task_id: str
    version: int


ReadingResponse = Annotated[
    ReadingAssistance | SemanticReadingAssistance,
    Field(discriminator="schema_version"),
]


def reading_assistance(
    grader: HttpGraderClient,
    *,
    task_id: str,
    version: int,
    rule: dict,
    answer: dict,
    prompt: str,
    reading_material: str,
) -> ReadingResponse:
    result = _PROCESSOR.validate_python(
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
        item = {
            "code": point.code,
            "reason": point.reason,
            "risks": point.risks,
            "subject": source["subject"],
            "evidence": evidence,
            "context": point.excerpts(reading_material, evidence),
        }
        if isinstance(point, _SemanticProcessorPoint):
            item["semantic"] = point.quotations(reading_material, _text_answer(answer))
        points.append(item)
    if by_code:
        raise ValueError("Unknown evidence point")
    response = (
        SemanticReadingAssistance
        if result.schema_version == "reading-evidence-v3"
        else ReadingAssistance
    )
    return response(
        **result.model_dump(exclude={"points"}), points=points, task_id=task_id, version=version
    )
