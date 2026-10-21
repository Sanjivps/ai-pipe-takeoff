"""User management for admins (``/api/users``)."""
from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import DB
from app.auth import AdminUser, service
from app.auth import passwords
from app.auth.models import User
from app.auth.schemas import UserCreate, UserOut, UserResult, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


def user_out(user: User) -> UserOut:
    out = UserOut.model_validate(user)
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
    session.commit()
    return UserResult(user=user_out(user), temporary_password=None if body.password else temporary)


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: str, _: AdminUser, session: DB) -> UserOut:
    return user_out(service.get_user(session, user_id))


@router.patch("/{user_id}", response_model=UserResult)
def update_user(user_id: str, body: UserUpdate, admin: AdminUser, session: DB) -> UserResult:
    user = service.get_user(session, user_id)
    service.update_user(session, admin, user, name=body.name, role=body.role, active=body.active)
    temporary = None
    if body.reset_password or body.password:
        if user.id == admin.id:
            raise service.Forbidden("Use Change password to change your own password.")
        new = service.reset_password(session, user, body.password)
        temporary = None if body.password else new
    session.commit()
    return UserResult(user=user_out(user), temporary_password=temporary)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_user(user_id: str, admin: AdminUser, session: DB) -> Response:
    """Deactivate (accounts are never deleted, so their history keeps a name): signs them out
    everywhere and blocks sign-in. ``PATCH {"active": true}`` restores access."""
    user = service.get_user(session, user_id)
    service.update_user(session, admin, user, active=False)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
