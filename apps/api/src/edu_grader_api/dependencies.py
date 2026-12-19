from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import CurrentPrincipal, get_current_principal
from .db import get_session
from .logging import get_secure_logger
from .models import (
    ACTIVE_PRIVACY_REQUEST_STATUSES,
    GuardianConsentStatus,
    PrivacyRequest,
    Role,
    StudentGuardianConsent,
)
from .settings import settings

logger = get_secure_logger(__name__)


def require_role(role: Role) -> Callable[[CurrentPrincipal], CurrentPrincipal]:
    def dependency(
        principal: Annotated[CurrentPrincipal, Depends(get_current_principal)],
    ) -> CurrentPrincipal:
        if principal.role is not role:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource not found")
        return principal

    return dependency


def require_any_role(*roles: Role) -> Callable[[CurrentPrincipal], CurrentPrincipal]:
    """Require one of the supplied platform roles without revealing the resource."""

    def dependency(
        principal: Annotated[CurrentPrincipal, Depends(get_current_principal)],
    ) -> CurrentPrincipal:
        if principal.role not in roles:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource not found")
        return principal

    return dependency


def require_curriculum_admin() -> Callable[[CurrentPrincipal], CurrentPrincipal]:
    """Restrict global curriculum writes to configured platform administrators."""

    def dependency(
        principal: Annotated[CurrentPrincipal, Depends(get_current_principal)],
    ) -> CurrentPrincipal:
        if (
            principal.role is not Role.ADMIN
            or principal.oidc_subject not in settings.curriculum_admin_subject_set
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource not found")
        return principal

    return dependency


def _has_guardian_consent(session: Session, student_id: UUID) -> bool:
    consent = session.get(StudentGuardianConsent, student_id)
    if consent is None:
        logger.warning(
            "guardian_consent.missing_record",
            extra={"fields": {"reason": "missing_record"}},
        )
    return consent is not None and (
        (
            not consent.requires_guardian_consent
            and consent.status is GuardianConsentStatus.NOT_REQUIRED
        )
        or (consent.requires_guardian_consent and consent.status is GuardianConsentStatus.GRANTED)
    )


def student_processing_restriction(session: Session, student_id: UUID) -> str | None:
    """Check the student whose data will be processed, even on a teacher request."""
    if not _has_guardian_consent(session, student_id):
        return "guardian consent required"
    active_request = session.scalar(
        select(PrivacyRequest.id).where(
            PrivacyRequest.student_id == student_id,
            PrivacyRequest.status.in_(ACTIVE_PRIVACY_REQUEST_STATUSES),
        )
    )
    return "data processing restricted" if active_request is not None else None


def require_student_consent(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.STUDENT))],
    session: Annotated[Session, Depends(get_session)],
) -> CurrentPrincipal:
    if not _has_guardian_consent(session, UUID(principal.user_id)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="guardian consent required",
        )
    return principal


def require_student_processing_allowed(
    principal: Annotated[CurrentPrincipal, Depends(require_role(Role.STUDENT))],
    session: Annotated[Session, Depends(get_session)],
) -> CurrentPrincipal:
    restriction = student_processing_restriction(session, UUID(principal.user_id))
    if restriction:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=restriction)
    return principal
