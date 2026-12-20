"""Versioned, on-demand estimates from distinct teacher-reviewed question versions."""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from math import exp2, fsum
from typing import Literal, NamedTuple
from uuid import UUID

from .practice_events import PracticeEvent, as_utc, replay

MODEL_VERSION = "practice-mastery-v3"
CORRECTION_WEIGHT = 0.5
MIN_EVIDENCE = 3
MIN_EFFECTIVE_WEIGHT = 2
STRONG_EFFECTIVE_WEIGHT = 5
MAX_STRONG_VARIANCE = 0.10
HALF_LIFE_DAYS = {"mathematics": 45, "english": 30}
DEVELOPING_THRESHOLD = 0.60
SECURE_THRESHOLD = 0.80
REVIEW_DAYS = {"weak": 1, "developing": 3, "secure": 7}


class Observation(NamedTuple):
    submitted_at: datetime
    score_ratio: float
    corrected: bool = False


@dataclass(frozen=True)
class Mastery:
    attempt_count: int
    correction_count: int
    mastery_percent: float | None
    level: str
    review_in_days: int | None
    days_since_last: int
    evidence_level: Literal["limited", "moderate", "strong"]
    model_version: str = MODEL_VERSION

    @property
    def review_due(self) -> bool:
        return self.review_in_days == 0

    @property
    def priority(self) -> tuple[bool, float]:
        if self.mastery_percent is None:
            return False, 0
        return self.review_due, max(0, SECURE_THRESHOLD * 100 - self.mastery_percent)


def estimate(
    evidence: Collection[Observation | tuple[datetime, float]],
    *,
    now: datetime,
    subject: str,
) -> Mastery:
    """Weight older work less, age the evidence without inventing new failures."""
    cutoff = as_utc(now)
    ages = []
    for row in evidence:
        when, ratio, corrected = Observation(*row)
        ages.append(((cutoff - as_utc(when)).days, ratio, corrected))
    if not ages or any(age < 0 or not 0 <= score <= 1 for age, score, _ in ages):
        raise ValueError("Expected non-empty, valid evidence through the replay cutoff")
    half_life = HALF_LIFE_DAYS[subject]
    days = min(age for age, _, _ in ages)
    n = len(ages)
    corrections = sum(corrected for _, _, corrected in ages)
    # Corrections replace earlier work. Reduce the strength of the evidence
    # without changing the teacher's score or its influence on the percentage.
    effective = fsum(
        exp2(-age / half_life) * (CORRECTION_WEIGHT if corrected else 1)
        for age, _, corrected in ages
    )
    if n < MIN_EVIDENCE or effective < MIN_EFFECTIVE_WEIGHT:
        return Mastery(n, corrections, None, "insufficient", None, days, "limited")

    # Use relative ages for the estimate, absolute ages for sufficiency. A
    # quiet week alone must not turn a mastered topic into a weaker one.
    weighted = [(exp2((days - age) / half_life), ratio) for age, ratio, _ in ages]
    weight = fsum(w for w, _ in weighted)
    credit = fsum(w * score for w, score in weighted)
    mean = credit / weight
    variance = fsum(w * (score - mean) ** 2 for w, score in weighted) / weight
    strong = effective >= STRONG_EFFECTIVE_WEIGHT and variance <= MAX_STRONG_VARIANCE
    ratio = (1 + credit) / (2 + weight)
    if ratio < DEVELOPING_THRESHOLD:
        level = "weak"
    elif ratio < SECURE_THRESHOLD:
        level = "developing"
    else:
        level = "secure"
    return Mastery(
        n,
        corrections,
        round(100 * ratio, 1),
        level,
        max(0, REVIEW_DAYS[level] - days),
        days,
        "strong" if strong else "moderate",
    )


def replay_mastery(
    snapshot: Iterable[PracticeEvent], *, tenant_id: UUID, student_id: UUID, as_of: datetime
) -> dict[tuple[UUID, str, UUID], Mastery]:
    """Replay from frozen learning facts only, without consulting live mappings."""
    groups = defaultdict(list)
    for event in replay(snapshot, tenant_id=tenant_id, student_id=student_id, as_of=as_of):
        key = event.class_id, event.subject, event.objective_revision_id
        groups[key].append(
            Observation(
                event.submitted_at,
                event.score_ratio,
                event.event_type == "correction_published",
            )
        )
    return {key: estimate(rows, now=as_of, subject=key[1]) for key, rows in groups.items()}
