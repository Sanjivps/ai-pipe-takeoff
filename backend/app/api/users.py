"""User management for admins (``/api/users``).

Every change is recorded in the history (``app.services.history_admin``, install-wide events
with no project) and listed for admins by ``GET /users/history``, together with sign-in
activity and deleted projects.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB
from app.api.history import event_out
from app.auth import AdminUser, service
from app.auth import passwords
from app.auth.models import User
from app.auth.schemas import UserCreate, UserOut, UserResult, UserUpdate
from app.models_audit import AuditEvent
from app.schemas_audit import AuditEventOut
from app.services import history_admin
from app.services.errors import InvalidInput

router = APIRouter(prefix="/users", tags=["users"])

MAX_HISTORY = 200


def user_out(user: User) -> UserOut:
    out = UserOut.model_validate(user)
    out.password_change_reason = service.change_reason(user)  # type: ignore[assignment]
    if out.locked_until is not None and out.locked_until <= service.now_utc():
        out.locked_until = None
    return out


@router.get("", response_model=list[UserOut])
def list_users(_: AdminUser, session: DB) -> list[UserOut]:
    return [user_out(u) for u in service.list_users(session)]


@router.post("", response_model=UserResult, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, _: AdminUser, session: DB) -> UserResult:
    """Add a teammate. Without ``password`` a temporary one is generated and returned once; either
    way they are asked to choose their own password at first sign-in."""
    temporary = body.password or passwords.temporary_password()
    user = service.create_user(
        session, email=body.email, name=body.name, role=body.role, password=temporary, must_change_password=True
    )
    history_admin.record_user_create(session, user, temporary=not body.password)
    session.commit()
    return UserResult(user=user_out(user), temporary_password=None if body.password else temporary)


#: ``kind`` filters of ``GET /users/history``.
HISTORY_KINDS = {
    "accounts": (AuditEvent.entity_type == "user") & AuditEvent.action.not_in(history_admin.SIGN_IN_ACTIONS),
    "sign_ins": (AuditEvent.entity_type == "user") & AuditEvent.action.in_(history_admin.SIGN_IN_ACTIONS),
    "projects": AuditEvent.entity_type == "project",
}


@router.get("/history", response_model=list[AuditEventOut])
def account_history(
    _: AdminUser, session: DB, limit: int = 50, before: Optional[int] = None, kind: Optional[str] = None
) -> list[AuditEventOut]:
    """Install-wide history, newest first: account changes (added, role or name changed,
    password reset, deactivated, reactivated), sign-in activity (signed in / out, failed
    sign-ins, lockouts) and deleted projects. ``kind``: comma-separated ``accounts``,
    ``sign_ins``, ``projects`` (default: all). Page with ``before`` = the id of the last event
    received."""
    if not 1 <= limit <= MAX_HISTORY:
        raise InvalidInput(f"limit must be between 1 and {MAX_HISTORY}")
    q = select(AuditEvent).where(AuditEvent.project_id.is_(None))
    if kind is not None and kind.strip():
        kinds = [k.strip() for k in kind.split(",") if k.strip()]
        unknown = [k for k in kinds if k not in HISTORY_KINDS]
        if unknown:
            raise InvalidInput(f"Unknown history kind '{unknown[0]}' (accounts, sign_ins, projects)")
        q = q.where(or_(*(HISTORY_KINDS[k] for k in kinds)))
    if before is not None:
        q = q.where(AuditEvent.id < before)
    q = q.order_by(AuditEvent.id.desc()).limit(limit).options(selectinload(AuditEvent.items))
    return [event_out(e) for e in session.scalars(q)]


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: str, _: AdminUser, session: DB) -> UserOut:
    return user_out(service.get_user(session, user_id))


@router.patch("/{user_id}", response_model=UserResult)
def update_user(user_id: str, body: UserUpdate, admin: AdminUser, session: DB) -> UserResult:
    user = service.get_user(session, user_id)
    before = history_admin.user_state(user)
    service.update_user(session, admin, user, name=body.name, role=body.role, active=body.active)
    temporary = None
    reset = bool(body.reset_password or body.password)
    if reset:
        if user.id == admin.id:
            raise service.Forbidden("Use Change password to change your own password.")
        new = service.reset_password(session, user, body.password)
        temporary = None if body.password else new
    history_admin.record_user_update(session, user, before, password_reset=reset, temporary=temporary is not None)
    session.commit()
    return UserResult(user=user_out(user), temporary_password=temporary)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_user(user_id: str, admin: AdminUser, session: DB) -> Response:
    """Deactivate (accounts are never deleted, so their history keeps a name): signs them out
    everywhere and blocks sign-in. ``PATCH {"active": true}`` restores access."""
    user = service.get_user(session, user_id)
    before = history_admin.user_state(user)
    service.update_user(session, admin, user, active=False)
    history_admin.record_user_update(session, user, before)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
