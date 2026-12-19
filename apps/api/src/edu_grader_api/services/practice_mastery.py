"""On-demand practice estimates. Inputs are distinct, finally graded question versions."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from math import fsum

MODEL_VERSION = "practice-mastery-v1"
MIN_EVIDENCE = 3
DEVELOPING_THRESHOLD = 0.60
SECURE_THRESHOLD = 0.80
REVIEW_DAYS = {"weak": 1, "developing": 3, "secure": 7}


@dataclass(frozen=True)
class Mastery:
    attempt_count: int
    mastery_percent: float | None
    level: str
    review_due: bool
    days_since_last: int

    @property
    def priority(self) -> tuple[bool, float]:
        # Sparse evidence never creates a weak-point ranking.
        if self.mastery_percent is None:
            return False, 0
        return self.review_due, max(0, SECURE_THRESHOLD * 100 - self.mastery_percent)


def estimate(evidence: Collection[tuple[datetime, float]], *, now: datetime) -> Mastery:
    """One equally weighted normalized score per version, with a Beta(1, 1) prior."""
    n = len(evidence)
    last = max(when for when, _ in evidence)
    if last.tzinfo is None:  # SQLite drops timezone information for UTC columns.
        last = last.replace(tzinfo=UTC)
    days = max(0, (now - last).days)
    if n < MIN_EVIDENCE:
        return Mastery(n, None, "insufficient", False, days)
    ratio = (1 + fsum(score for _, score in evidence)) / (2 + n)
    if ratio < DEVELOPING_THRESHOLD:
        level = "weak"
    elif ratio < SECURE_THRESHOLD:
        level = "developing"
    else:
        level = "secure"
    return Mastery(n, round(100 * ratio, 1), level, days >= REVIEW_DAYS[level], days)
