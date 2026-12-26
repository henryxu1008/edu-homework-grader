"""Explicit, read-only offline comparison. No student request imports this module."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from statistics import fmean
from typing import TYPE_CHECKING
from uuid import UUID

from .practice_events import replay_items
from .practice_follow_up import Work, follow_up
from .practice_mastery import MODEL_VERSION, estimate

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


ENGINE_VERSION = "1.5.0"
SHADOW_VERSION = "practice-bkt-shadow-v3"
PARAMETERS = {"prior": 0.2, "learns": 0.15, "forgets": 0.0, "guesses": 0.2, "slips": 0.1}


def _load_predictor() -> Callable[[tuple[bool, ...]], float]:
    """Use the pinned engine with fixed parameters. Never fit on evaluation labels."""
    try:
        if version("pyBKT") != ENGINE_VERSION:
            raise RuntimeError(f"Expected pyBKT=={ENGINE_VERSION}")
        import numpy as np
        from pyBKT.fit import predict_onestep
    except (ImportError, OSError) as exc:
        raise RuntimeError("Install the bkt-shadow extra in the offline environment") from exc

    model = {
        key: value if key == "prior" else np.array([value]) for key, value in PARAMETERS.items()
    }

    def predict(history: tuple[bool, ...]) -> float:
        # pyBKT encodes a miss as 1, full credit as 2 and an unobserved response as 0.
        # Only this binary prefix and the masked slot cross the engine boundary.
        n = len(history) + 1
        data = {
            "data": np.array([[*(1 + full for full in history), 0]], dtype=np.int32),
            "resources": np.ones(n, dtype=np.int32),
            "starts": np.array([1], dtype=np.int32),
            "lengths": np.array([n], dtype=np.int32),
            "gs_classes": np.zeros(n, dtype=np.int32),
        }
        emissions, _ = predict_onestep.run(model, data, parallel=False)
        probability = float(emissions[-1])
        if not 0 <= probability <= 1:
            raise ValueError("Invalid pyBKT prediction")
        return probability

    return predict


@dataclass(frozen=True)
class _Trial:
    full: bool
    bkt: float
    frequency: float
    v3: float | None
    stage: str


def _summarize(trials: list[_Trial]) -> dict:
    paired = [row for row in trials if row.v3 is not None]

    def mean_error(rows: list[_Trial], prediction: Callable[[_Trial], float]) -> float | None:
        # Signed error on exactly the population being compared. Opposing errors can cancel.
        return fmean(prediction(row) - row.full for row in rows) if rows else None

    return {
        "count": len(trials),
        "full_count": sum(row.full for row in trials),
        "bkt_brier": fmean((row.bkt - row.full) ** 2 for row in trials) if trials else None,
        "frequency_brier": fmean((row.frequency - row.full) ** 2 for row in trials)
        if trials
        else None,
        "paired_count": len(paired),
        "paired_bkt_brier": fmean((row.bkt - row.full) ** 2 for row in paired) if paired else None,
        "paired_frequency_brier": fmean((row.frequency - row.full) ** 2 for row in paired)
        if paired
        else None,
        "paired_v3_brier": fmean((row.v3 - row.full) ** 2 for row in paired) if paired else None,
        "mean_error": {
            "bkt": mean_error(trials, lambda row: row.bkt),
            "frequency": mean_error(trials, lambda row: row.frequency),
        },
        "paired_mean_error": {
            "bkt": mean_error(paired, lambda row: row.bkt),
            "frequency": mean_error(paired, lambda row: row.frequency),
            "v3": fmean(row.v3 - row.full for row in paired) if paired else None,
        },
    }


def _evaluate(
    history: Iterable[Work], *, tenant_id: UUID, student_id: UUID, as_of: datetime
) -> dict:
    """Evaluate the authorized first-attempt projection at each new assignment's opening."""
    by_event = {}
    for work in history:
        if work.first.attempt_number != 1 or by_event.setdefault(work.first, work) != work:
            raise ValueError("Invalid first-attempt history")
    groups = defaultdict(list)
    for event in replay_items(by_event, tenant_id=tenant_id, student_id=student_id, as_of=as_of):
        groups[event.class_id, event.subject, event.objective_revision_id].append(by_event[event])

    predict = None
    trials = []
    for group in groups.values():
        # Submission timestamps belong to the entire paper. Within a paper, use the
        # assigned order, never random item IDs (or outcomes), for BKT transitions.
        group.sort(
            key=lambda w: (
                w.first.submitted_at,
                w.opened_at,
                w.feedback_at,
                w.assignment_id,
                w.position,
            )
        )
        # Score each item separately. Parallel assignments or questions on a single
        # paper cannot teach the model about each other before their first opening.
        for target in group:
            if not target.fresh:
                continue
            visible = [
                work
                for work in group
                if work.assignment_id != target.assignment_id
                and work.feedback_at < target.opened_at
            ]
            # A repeat miss can start a cycle, but cannot be a fresh label or
            # become an additional observation for any of the three predictors.
            prior = [work for work in visible if work.fresh]
            if not prior:
                continue
            prefix = tuple(work.full for work in prior)
            if predict is None:
                predict = _load_predictor()
            bkt = predict(prefix)
            baseline = estimate(
                [(work.first.submitted_at, work.first.score_ratio) for work in prior],
                now=target.opened_at,
                subject=target.first.subject,
            ).mastery_percent
            # Classify the opportunity using only the prior feedback. Selecting the
            # worst score on a mixed paper, as the UI does, would bias the evaluation.
            loop = follow_up(visible)
            stage = "other"
            if loop and not loop.complete:
                if loop.due_at is None:
                    stage = "after_miss"
                elif target.opened_at >= loop.due_at:
                    stage = "retest_14d"
            trials.append(
                _Trial(
                    target.full,
                    bkt,
                    (1 + sum(prefix)) / (2 + len(prefix)),
                    baseline / 100 if baseline is not None else None,
                    stage,
                )
            )

    return {
        "version": SHADOW_VERSION,
        "engine": f"pyBKT=={ENGINE_VERSION}" if trials else None,
        "parameters": PARAMETERS.copy(),
        "baseline": MODEL_VERSION,
        "next_fresh": _summarize(trials),
        "after_miss": _summarize([row for row in trials if row.stage == "after_miss"]),
        "retest_14d": _summarize([row for row in trials if row.stage == "retest_14d"]),
    }


def compare_practice(session: "Session", *, tenant_id: UUID, student_id: UUID) -> dict:
    """Opt-in only. Reauthorize on every run and return aggregate diagnostics only."""
    from .personal_practice import practice_history

    as_of, history = practice_history(session, tenant_id=tenant_id, student_id=student_id)
    return _evaluate(history, tenant_id=tenant_id, student_id=student_id, as_of=as_of)
