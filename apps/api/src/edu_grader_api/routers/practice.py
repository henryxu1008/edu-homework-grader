"""Self-check an eligible past mistake without writing an attempt or a grade."""

import math
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import CurrentPrincipal
from ..db import get_session
from ..dependencies import require_student_processing_allowed
from ..models import (
    Assignment,
    AssignmentItem,
    AssignmentStatus,
    Enrollment,
    QuestionVersion,
    VersionStatus,
)
from ..services.assignments import (
    MathAnswerValidationError,
    is_mathjson_item,
    normalize_answer_for_item,
)
from ..services.grader import HttpGraderClient
from ..services.personal_practice import get_practice_items
from ..settings import settings

router = APIRouter(prefix="/v1/student/practice", tags=["student assignments"])


class PracticeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=500)


class PracticeMathAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["mathjson-v1"]
    latex: str = Field(min_length=1, max_length=2000)
    mathjson: object


class PracticeFeedback(BaseModel):
    outcome: Literal["correct", "retry", "review"]
    score: float
    max_score: float
    requires_review: bool


@router.post("/{item_id}/check")
def check_practice_answer(
    item_id: UUID,
    body: PracticeAnswer | PracticeMathAnswer,
    response: Response,
    principal: Annotated[CurrentPrincipal, Depends(require_student_processing_allowed)],
    session: Annotated[Session, Depends(get_session)],
) -> PracticeFeedback:
    response.headers["Cache-Control"] = "private, no-store"
    tenant_id, student_id = UUID(principal.tenant_id), UUID(principal.user_id)
    # Recheck publication, eligibility and outstanding assignments at submission time.
    # An item id from a cached page must never authorize testing a pending assignment.
    items = get_practice_items(session, tenant_id=tenant_id, student_id=student_id)
    if not any(row["item_id"] == str(item_id) and row["target"] is None for row in items):
        raise HTTPException(status_code=404, detail="resource not found")
    item = session.scalar(
        select(AssignmentItem)
        .join(QuestionVersion, AssignmentItem.question_version_id == QuestionVersion.id)
        .join(Assignment, Assignment.id == AssignmentItem.assignment_id)
        .join(Enrollment, Enrollment.class_id == Assignment.class_id)
        .where(
            AssignmentItem.id == item_id,
            Assignment.tenant_id == tenant_id,
            Enrollment.student_id == student_id,
            Assignment.status == AssignmentStatus.PUBLISHED,
            QuestionVersion.status == VersionStatus.PUBLISHED,
            QuestionVersion.question_type.in_(("M1", "M2", "E1", "E4")),
        )
    )
    if item is None or (item.question_version.question_type == "M2" and not is_mathjson_item(item)):
        raise HTTPException(status_code=404, detail="resource not found")

    version = item.question_version
    payload = (
        body.model_dump()
        if isinstance(body, PracticeMathAnswer)
        else {"format": "text-v1", "text": body.text}
    )
    try:
        grader = HttpGraderClient(settings.grader_base_url)
        answer = normalize_answer_for_item(item, payload, grader)
        result = grader.grade(
            version.question_type,
            version.rule_json,
            answer,
            policy_version=version.grading_policy.policy_version
            if version.grading_policy
            else None,
        )
        maximum = result.evidence.get("max_score", version.rule_json.get("max_score", 1))
        score = result.score
        if (
            any(type(x) not in (int, float) or not math.isfinite(x) for x in (maximum, score))
            or not 0 <= score <= maximum
            or maximum <= 0
            or result.decision not in {"auto_accepted", "auto_rejected", "partial", "needs_review"}
            or any(
                feedback.get("type") == "dependency"
                for feedback in result.evidence.get("feedback", [])
            )
        ):
            raise ValueError("Unusable practice score")
    except MathAnswerValidationError:
        raise HTTPException(status_code=422, detail="invalid practice answer") from None
    except Exception:
        # Do not present infrastructure failures as wrong answers or echo grader evidence.
        raise HTTPException(status_code=503, detail="practice check unavailable") from None

    review = (
        version.question_type == "E4"
        or result.decision == "needs_review"
        or result.evidence.get("requires_review") is True
    )
    correct = result.decision == "auto_accepted" and math.isclose(score, maximum)
    return PracticeFeedback(
        outcome="review" if review else "correct" if correct else "retry",
        score=score,
        max_score=maximum,
        requires_review=review,
    )
