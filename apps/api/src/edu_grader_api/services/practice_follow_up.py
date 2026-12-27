"""One observable follow-up per objective, separate from mastery estimation."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from .practice_events import PracticeEvent, as_utc

RETEST_DELAY = timedelta(days=14)
FOLLOW_UP_VERSION = "practice-follow-up-v1"
Focus = Literal["source", "new_question", "retest"]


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
    def stages(self) -> dict[Focus, Work | None]:
        return {"source": self.source, "new_question": self.new_question, "retest": self.retest}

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


@dataclass(frozen=True)
class NextStep:
    """An instruction, its evidence and an optional reference within the same follow-up."""

    action: Literal[
        "review_feedback",
        "try_new",
        "await_new",
        "await_result",
        "review",
        "wait_retest",
        "take_retest",
        "await_retest",
        "reflect",
    ]
    reason: Literal[
        "first_miss",
        "correction_miss",
        "correction_full",
        "submitted",
        "review_due",
        "new_full",
        "retest_due",
        "retest_full",
    ]
    focus: Focus
    version: str = "practice-next-step-v1"


def next_step(
    loop: FollowUp, *, now: datetime, review_due: bool, has_target: bool, pending: bool
) -> NextStep:
    """First attempts determine the timeline. Later feedback can still need attention."""
    focus: Focus = "retest" if loop.retest else "new_question" if loop.new_question else "source"
    if pending and not has_target:
        return NextStep("await_result", "submitted", focus)
    # A later whole-paper correction can lower even a full first score. Never
    # describe this as mastery or move an already observed first-attempt clock.
    corrections = {
        name: work.current.published_at
        for name, work in loop.stages.items()
        if work and work.correction == "miss" and work.current.published_at >= loop.last.feedback_at
    }
    if corrections:
        return NextStep(
            "review_feedback", "correction_miss", max(corrections, key=corrections.__getitem__)
        )
    if not loop.last.full:
        if loop.last.correction == "full":
            return NextStep("try_new" if has_target else "await_new", "correction_full", focus)
        return NextStep("review_feedback", "first_miss", focus)
    if loop.due_at and as_utc(now) >= loop.due_at:
        return NextStep("take_retest" if has_target else "await_retest", "retest_due", focus)
    if review_due:
        return NextStep("review", "review_due", "source")
    if loop.complete:
        return NextStep("reflect", "retest_full", focus)
    return NextStep("wait_retest", "new_full", focus)


def follow_up(history: Iterable[Work]) -> FollowUp | None:
    """The current student-facing cycle."""
    return replay_follow_up(history)[0]


def replay_follow_up(history: Iterable[Work]) -> tuple[FollowUp | None, set[UUID]]:
    """Replay in first-open order. One submission cannot verify itself.

    Keep the first successful new question as the clock anchor. Further early
    successes cannot postpone a retest. A fresh miss requires another success.
    Keep completed or superseded mistakes out of the shortlist, even across cycles.
    """
    state = None
    superseded = set()
    earlier_misses = set()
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
            superseded.add(state.source.first.assignment_item_id)
            state = FollowUp(state.retest, work)
        elif state.due_at and work.opened_at >= state.due_at:
            state = FollowUp(state.source, state.new_question, work)
            if state.complete:
                superseded.add(state.source.first.assignment_item_id)
        elif not state.due_at or not work.full:
            if state.new_question and not state.new_question.full:
                earlier_misses.add(state.new_question.first.assignment_item_id)
            if work.full:
                superseded.update(earlier_misses)
                earlier_misses.clear()
            state = FollowUp(state.source, work)
    return state, superseded


def days_until(due_at: datetime, now: datetime) -> int:
    # Count a partial day as remaining until the exact UTC boundary.
    return max(0, -(as_utc(now) - due_at).days)
