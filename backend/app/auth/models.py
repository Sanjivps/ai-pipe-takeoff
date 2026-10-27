"""Account tables: ``users`` and server-side ``auth_sessions``.

Registered on the shared ``app.models.Base`` so ``init_db`` creates them with the rest.
A session row is keyed by the SHA-256 of its cookie token: the token itself is never stored,
so a copy of the database cannot be used to sign in.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, new_id, utcnow

ROLES: tuple[str, ...] = ("admin", "estimator", "viewer")


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    #: Stored lower-case (see ``service.normalize_email``).
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(16), default="estimator")
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Set for accounts created or reset by an admin: the app asks for a new password after sign-in.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Why the password must change: ``temporary`` (set by an admin) or ``policy`` (the password
    #: no longer meets the password rules); None when it need not change.
    password_change_reason: Mapped[Optional[str]] = mapped_column(String(16), default=None)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(default=None)
    password_changed_at: Mapped[Optional[datetime]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(default=None)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    #: SHA-256 hex of the cookie token.
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), default=None)
    user_agent: Mapped[Optional[str]] = mapped_column(String(300), default=None)
