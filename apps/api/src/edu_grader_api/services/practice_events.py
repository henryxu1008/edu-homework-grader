"""Read-only learning evidence projected from published grades for one student.

Replay uses an entire authorized snapshot, never a timestamp as an incremental
cursor. A newly opened correction removes the original from the source snapshot.
No queue, event archive, or additional copy of student data is persisted.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def as_utc(value: datetime) -> datetime:
    # SQLite exposes UTC timestamps without tzinfo.
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


class PracticeEvent(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    schema_version: Literal["practice-evidence-v1"] = "practice-evidence-v1"
    tenant_id: UUID
    student_id: UUID
    class_id: UUID
    subject: Literal["english", "mathematics"]
    objective_revision_id: UUID
    question_version_id: UUID
    assignment_item_id: UUID
    publication_id: UUID
    attempt_answer_id: UUID
    attempt_number: int = Field(ge=1)
    decision_id: UUID
    decision_version: int = Field(ge=0)
    decision: Literal["adjust_score", "confirm"]
    submitted_at: datetime
    published_at: datetime
    reviewed_at: datetime
    event_type: Literal["grade_published", "correction_published"]
    score_ratio: float = Field(ge=0, le=1)

    @field_validator("submitted_at", "published_at", "reviewed_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        return as_utc(value)

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if (self.event_type == "correction_published") != (self.attempt_number > 1):
            raise ValueError("Inconsistent publication type")
        return self

    @property
    def event_key(self) -> tuple[UUID, UUID, UUID, int]:
        # A single publication may cover several answers.
        return self.tenant_id, self.publication_id, self.attempt_answer_id, self.decision_version


def replay_items(
    snapshot: Iterable[PracticeEvent], *, tenant_id: UUID, student_id: UUID, as_of: datetime
) -> tuple[PracticeEvent, ...]:
    """Resolve revisions per assignment item, preserving repeat exposures for follow-up."""
    cutoff = as_utc(as_of)
    seen = {}
    for raw in snapshot:
        event = PracticeEvent.model_validate(raw)
        if event.tenant_id != tenant_id or event.student_id != student_id:
            raise ValueError("Mismatched practice scope")
        if max(event.submitted_at, event.reviewed_at, event.published_at) > cutoff:
            continue
        if seen.setdefault(event.event_key, event) != event:
            raise ValueError("Conflicting practice event")

    # Sort before resolving to catch contradictory revisions even if a later
    # correction was delivered first.
    by_item = {}
    for event in sorted(seen.values(), key=lambda e: (e.attempt_number, e.decision_version)):
        previous = by_item.get(event.assignment_item_id)
        if (
            previous
            and event.attempt_number == previous.attempt_number
            and event.decision_version == previous.decision_version
        ):
            raise ValueError("Ambiguous publication revision")
        by_item[event.assignment_item_id] = event

    return tuple(by_item.values())


def replay(
    snapshot: Iterable[PracticeEvent], *, tenant_id: UUID, student_id: UUID, as_of: datetime
) -> tuple[PracticeEvent, ...]:
    """Resolve revisions before collapsing repeated versions within each objective."""
    by_item = replay_items(snapshot, tenant_id=tenant_id, student_id=student_id, as_of=as_of)
    # Business time, not delivery order, selects the latest distinct work.
    latest = {}
    for event in sorted(by_item, key=lambda e: (e.submitted_at, e.published_at, e.event_key)):
        key = (
            event.class_id,
            event.subject,
            event.objective_revision_id,
            event.question_version_id,
        )
        latest[key] = event
    return tuple(latest.values())
