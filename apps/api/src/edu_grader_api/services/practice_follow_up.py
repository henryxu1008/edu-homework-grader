"""One observable follow-up per objective, separate from mastery estimation."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from .practice_events import PracticeEvent, as_utc

RETEST_DELAY = timedelta(days=14)
FOLLOW_UP_VERSION = "practice-follow-up-v1"


@dataclass(frozen=True)
class Work:
    """Only a verified chain can pair an initial grade with a later correction."""

    assignment_id: UUID
    opened_at: datetime
    first: PracticeEvent
    current: PracticeEvent
    fresh: bool
    position: int

    @property
    def feedback_at(self) -> datetime:
        # Later whole-assignment corrections can concern other questions.
        # They must never move the boundary for an already observed follow-up.
        return self.first.published_at

    @property
    def full(self) -> bool:
        return self.first.score_ratio == 1

    @property
    def correction(self) -> str | None:
        if self.current.attempt_number == 1:
            return None
        return "full" if self.current.score_ratio == 1 else "miss"


@dataclass(frozen=True)
class FollowUp:
    source: Work
    new_question: Work | None = None
    retest: Work | None = None

    @property
    def last(self) -> Work:
        return self.retest or self.new_question or self.source

    @property
    def due_at(self) -> datetime | None:
        if self.new_question and self.new_question.full and not self.retest:
            return self.new_question.feedback_at + RETEST_DELAY
        return None

    @property
    def complete(self) -> bool:
        return bool(self.retest and self.retest.full)

    def after_feedback(self, assignment_id: UUID, opened_at: datetime) -> bool:
        return assignment_id != self.last.assignment_id and opened_at > self.last.feedback_at


def follow_up(history: Iterable[Work]) -> FollowUp | None:
    """The current student-facing cycle."""
    return replay_follow_up(history)[0]


def replay_follow_up(history: Iterable[Work]) -> tuple[FollowUp | None, set[UUID]]:
    """Replay in first-open order. One submission cannot verify itself.

    Keep the first successful new question as the clock anchor. Further early
    successes cannot postpone a retest. A fresh miss requires another success.
    Remember each completed source by assignment item, even after a new cycle starts.
    """
    state = None
    completed_sources = set()
    # For mixed results in one submission, show the question still needing attention.
    for work in sorted(
        history, key=lambda w: (w.opened_at, w.first.submitted_at, w.full, w.first.event_key)
    ):
        if state and not state.after_feedback(work.assignment_id, work.opened_at):
            continue
        if state is None or state.complete:
            if not work.full:
                state = FollowUp(work)
            continue
        if not work.fresh:
            continue
        if state.retest:
            # The previous delayed miss is the source of a new cycle.
            state = FollowUp(state.retest, work)
        elif state.due_at and work.opened_at >= state.due_at:
            state = FollowUp(state.source, state.new_question, work)
            if state.complete:
                completed_sources.add(state.source.first.assignment_item_id)
        elif not state.due_at or not work.full:
            state = FollowUp(state.source, work)
    return state, completed_sources


def days_until(due_at: datetime, now: datetime) -> int:
    # Count a partial day as remaining until the exact UTC boundary.
    return max(0, -(as_utc(now) - due_at).days)
