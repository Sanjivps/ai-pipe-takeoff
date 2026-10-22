"""User accounts, sessions and access control.

Other modules only need ``request.state.user`` (an ``AuthUser`` with ``id``, ``email``, ``name``
and ``role`` — ``'admin' | 'estimator' | 'viewer'`` — or ``None`` when no one is signed in) or
the dependencies below. See ``middleware`` for what is enforced on every request and
docs/DEPLOYMENT.md for configuration.
"""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Depends, Request

from app.auth.service import AuthUser, Forbidden, auth_mode
from app.services.errors import ServiceError


class Unauthorized(ServiceError):
    status_code = 401


def current_user(request: Request) -> Optional[AuthUser]:
    """The signed-in user, or None (no accounts yet, or sign-in not required)."""
    return getattr(request.state, "user", None)


def require_user(request: Request) -> AuthUser:
    user = current_user(request)
    if user is None:
        if auth_mode() == "accounts":
            raise Unauthorized("Sign in required")
        raise Forbidden("Sign-in isn’t set up on this install yet.")
    return user


def require_admin(request: Request) -> AuthUser:
    user = require_user(request)
    if user.role != "admin":
        raise Forbidden("Only admins can do this.")
    return user


CurrentUser = Annotated[Optional[AuthUser], Depends(current_user)]
SignedInUser = Annotated[AuthUser, Depends(require_user)]
AdminUser = Annotated[AuthUser, Depends(require_admin)]

__all__ = ["AdminUser", "AuthUser", "CurrentUser", "SignedInUser", "current_user", "require_admin", "require_user"]
