"""Offline one-to-one alignment of rubric points to independent answer facts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import fsum, inf, isclose, isfinite
from numbers import Real
from typing import Literal


@dataclass(frozen=True)
class Assignment:
    state: Literal["matched", "unmatched", "ambiguous"]
    index: int | None = None


def _finite(value: float) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _edge(score: float | None) -> float:
    if score is None:
        return -inf
    if not _finite(score):
        raise ValueError("Identity scores must be finite numbers or None")
    return float(score) if score > 0 else -inf


def assign(
    scores: Sequence[Sequence[float | None]], *, margin: float = 0.0
) -> tuple[Assignment, ...]:
    """Match each rubric row to at most one answer column by identity alone.

    Pass None for conflicting identities. Nonpositive scores also forbid a pair.
    Compare quantities only *after* matching. A row is ambiguous if another
    assignment within the absolute total-score margin changes its partner,
    including a change between a real partner and no partner.
    """
    if not _finite(margin) or margin < 0:
        raise ValueError("Assignment margin must be finite and nonnegative")
    size = len(scores)
    if not size:
        return ()
    width = len(scores[0])
    if any(len(row) != width for row in scores):
        raise ValueError("Identity scores must be rectangular")

    try:
        from scipy.optimize import linear_sum_assignment
    except ImportError as error:
        raise ImportError("Offline reading assignment requires scipy") from error

    # A private zero-weight column per row allows abstention. Interchanging two
    # unmatched rows' placeholders must never create an apparent ambiguity.
    weights = [[_edge(s) for s in row] + [-inf] * size for row in scores]
    for i, row in enumerate(weights):
        row[width + i] = 0.0

    _, optimum = linear_sum_assignment(weights, maximize=True)
    result = []
    for i, column in enumerate(optimum.tolist()):
        row = weights[i]
        if not any(isfinite(w) for w in row[:width]):
            result.append(Assignment("unmatched"))
            continue

        # The best solution excluding this edge is the strongest possible
        # competitor for this row. One extra solve per row covers all ties.
        chosen = row[column]
        row[column] = -inf
        _, other = linear_sum_assignment(weights, maximize=True)
        row[column] = chosen
        changed = (optimum != other).nonzero()[0]
        best = fsum(weights[j][optimum[j]] for j in changed)
        alternative = fsum(weights[j][other[j]] for j in changed) + margin
        if alternative >= best or isclose(alternative, best, rel_tol=1e-15):
            result.append(Assignment("ambiguous"))
        elif column < width:
            result.append(Assignment("matched", column))
        else:
            result.append(Assignment("unmatched"))
    return tuple(result)
