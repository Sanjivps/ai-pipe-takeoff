"""Request / response models for ``/api/auth`` and ``/api/users``."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["admin", "estimator", "viewer"]
Mode = Literal["open", "password", "setup", "accounts"]
#: ``temporary``: set by an admin (new account or reset). ``policy``: the password no longer
#: meets the install's password rules (checked when the user signs in).
ChangeReason = Literal["temporary", "policy"]


class AuthUserOut(BaseModel):
    """The signed-in user."""

    id: str
    email: str
    name: str
    role: Role
    must_change_password: bool = False
    password_change_reason: Optional[ChangeReason] = None


class AuthStatus(BaseModel):
    """What the web app needs before it shows anything: how this install signs in, and who is signed in."""

    mode: Mode
    #: The API refuses requests without a session (``accounts``/``setup``) or the shared password (``password``).
    auth_required: bool
    #: No account exists yet: first-run setup (``POST /api/auth/setup``) is available.
    setup_required: bool
    user: Optional[AuthUserOut] = None
    #: Shortest password the server accepts (``PASSWORD_MIN_LENGTH``), for the forms' hints.
    password_min_length: int = 12


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class SetupRequest(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(max_length=400)
    password: str = Field(max_length=1024)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    role: Role
    active: bool
    must_change_password: bool
    password_change_reason: Optional[ChangeReason] = None
    #: Locked by repeated failed sign-ins until this time (an admin reset unlocks it).
    locked_until: Optional[datetime] = None
    created_at: datetime
    last_login_at: Optional[datetime] = None


class UserCreate(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(max_length=400)
    role: Role = "estimator"
    #: Omit to generate a temporary password (returned once in ``temporary_password``).
    password: Optional[str] = Field(default=None, max_length=1024)


class UserUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=400)
    role: Optional[Role] = None
    active: Optional[bool] = None
    #: True: set a new temporary password (``password`` if given, otherwise generated), unlock
    #: the account, sign it out everywhere and ask for a new password at the next sign-in.
    reset_password: bool = False
    password: Optional[str] = Field(default=None, max_length=1024)


class UserResult(BaseModel):
    user: UserOut
    #: Only after a create or a password reset: give it to the user; it is not shown again.
    temporary_password: Optional[str] = None
