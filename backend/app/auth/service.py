"""Accounts, sign-in, sessions and the install's sign-in mode.

Modes (``auth_mode``), decided per request:

``accounts``  at least one user account exists: every API call needs a session cookie
              (unless ``AUTH_REQUIRED=false``, which lets requests without one through).
``password``  no accounts yet and ``APP_PASSWORD`` is set: the legacy shared password
              (HTTP Basic) guards everything. Creating the first account supersedes it.
``setup``     no accounts, no shared password, ``AUTH_REQUIRED=true``: only first-run setup
              (and the health check) answer until the first admin is created.
``open``      no accounts and sign-in not required: single-user local install, no sign-in.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import db
from app.auth import passwords
from app.auth.models import ROLES, AuthSession, User
from app.auth.ratelimit import FailureWindow
from app.config import Settings, get_settings
from app.services.errors import Conflict, InvalidInput, NotFound, ServiceError

log = logging.getLogger(__name__)

Mode = Literal["open", "password", "setup", "accounts"]
Role = Literal["admin", "estimator", "viewer"]

#: How often a session's expiry slides forward (writes at most once per interval per session).
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
#: Failed sign-ins from one client address within the window before it is slowed down.
IP_FAILURE_LIMIT = 30
IP_FAILURE_WINDOW_S = 15 * 60

ip_failures = FailureWindow(IP_FAILURE_LIMIT, IP_FAILURE_WINDOW_S)
#: Mirrors account lockout for emails that have no account, so both answer the same way.
unknown_email_failures = FailureWindow(5, 15 * 60)

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")


class TooManyAttempts(ServiceError):
    status_code = 429

    def __init__(self, detail: str, retry_after_s: float) -> None:
        super().__init__(detail)
        self.retry_after_s = int(max(1, retry_after_s))
        #: Set when this attempt is the one that locked ``account`` (for the history).
        self.locked_account: Optional[User] = None


class BadCredentials(ServiceError):
    status_code = 401

    def __init__(self, detail: str, *, account: Optional[User] = None, deactivated: bool = False) -> None:
        super().__init__(detail)
        #: The existing account the attempt was for (None for an unknown email).
        self.account = account
        self.deactivated = deactivated


class Forbidden(ServiceError):
    status_code = 403


@dataclass(frozen=True)
class AuthUser:
    """The signed-in user, as set on ``request.state.user`` for every authenticated request."""

    id: str
    email: str
    name: str
    role: Role
    must_change_password: bool = False
    #: ``temporary`` (set by an admin) or ``policy`` (no longer meets the password rules).
    password_change_reason: Optional[str] = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_edit(self) -> bool:
        return self.role != "viewer"


def change_reason(user: User) -> Optional[str]:
    """Why ``user`` must choose a new password (None when they need not)."""
    if not user.must_change_password:
        return None
    return user.password_change_reason if user.password_change_reason in ("temporary", "policy") else "temporary"


def auth_user(user: User) -> AuthUser:
    return AuthUser(user.id, user.email, user.name, user.role,  # type: ignore[arg-type]
                    bool(user.must_change_password), change_reason(user))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def token_id(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


# ----------------------------------------------------------------------- users-exist cache

_cache_lock = threading.Lock()
#: database URL -> (users exist, monotonic time checked)
_users_exist: dict[str, tuple[bool, float]] = {}
_NO_USERS_RECHECK_S = 1.0


def reset_cache() -> None:
    with _cache_lock:
        _users_exist.clear()


def users_exist() -> bool:
    """Whether any account exists. Once true it stays true (accounts are deactivated, never
    deleted), so it is cached for good; "none yet" is re-checked about once a second so an
    account created by another process (``python -m app.auth.cli``) is noticed."""
    url = get_settings().database_url
    now = time.monotonic()
    with _cache_lock:
        hit = _users_exist.get(url)
    if hit is not None and (hit[0] or now - hit[1] < _NO_USERS_RECHECK_S):
        return hit[0]
    try:
        with db.new_session() as session:
            exists = session.scalar(select(User.id).limit(1)) is not None
    except SQLAlchemyError:
        exists = False  # tables not created yet
    with _cache_lock:
        _users_exist[url] = (exists, now)
    return exists


def _mark_users_exist() -> None:
    with _cache_lock:
        _users_exist[get_settings().database_url] = (True, time.monotonic())


def auth_mode(settings: Settings | None = None) -> Mode:
    settings = settings or get_settings()
    if users_exist():
        return "accounts"
    if settings.APP_PASSWORD:
        return "password"
    if settings.AUTH_REQUIRED:
        return "setup"
    return "open"


def sign_in_required(mode: Mode, settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    if mode == "accounts":
        return settings.AUTH_REQUIRED is not False
    return mode in ("password", "setup")


# ----------------------------------------------------------------------- validation

def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 254 or not _EMAIL_RE.match(e):
        raise InvalidInput("Enter a valid email address.")
    return e


def clean_name(name: str) -> str:
    n = " ".join((name or "").split())
    if not n:
        raise InvalidInput("Enter a name.")
    if len(n) > 200:
        raise InvalidInput("The name is too long (max 200 characters).")
    return n


def check_role(role: str) -> Role:
    if role not in ROLES:
        raise InvalidInput(f"Role must be one of: {', '.join(ROLES)}.")
    return role  # type: ignore[return-value]


def password_problem(password: str, *, email: str = "", name: str = "") -> Optional[str]:
    """Why ``password`` breaks this install's password rules (``PASSWORD_*`` settings), or None."""
    settings = get_settings()
    return passwords.password_problem(
        password or "", email=email, name=name, min_length=settings.PASSWORD_MIN_LENGTH,
        check_common=settings.PASSWORD_CHECK_COMMON, blocked_words=settings.password_blocked_words,
    )


def check_password(password: str, *, email: str = "", name: str = "") -> None:
    problem = password_problem(password, email=email, name=name)
    if problem:
        raise InvalidInput(problem)


# ----------------------------------------------------------------------- users

def get_user(session: Session, user_id: str) -> User:
    user = session.get(User, user_id) if isinstance(user_id, str) and len(user_id) <= 64 else None
    if user is None:
        raise NotFound("User not found")
    return user


def find_user(session: Session, email: str) -> Optional[User]:
    return session.scalar(select(User).where(User.email == email.strip().lower()))


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.active.desc(), func.lower(User.name), User.email)))


def create_user(
    session: Session,
    *,
    email: str,
    name: str,
    role: str,
    password: str,
    must_change_password: bool = False,
) -> User:
    email = normalize_email(email)
    name = clean_name(name)
    role = check_role(role)
    check_password(password, email=email, name=name)
    if find_user(session, email) is not None:
        raise Conflict("An account with this email already exists.")
    user = User(
        email=email,
        name=name,
        role=role,
        password_hash=passwords.hash_password(password),
        active=True,
        must_change_password=must_change_password,
        password_change_reason="temporary" if must_change_password else None,
        failed_logins=0,
        password_changed_at=now_utc(),
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise Conflict("An account with this email already exists.") from None
    _mark_users_exist()
    return user


_setup_lock = threading.Lock()


def setup_first_admin(session: Session, *, email: str, name: str, password: str) -> User:
    """Create the first account (an admin). Refused once any account exists."""
    with _setup_lock:
        if session.scalar(select(User.id).limit(1)) is not None:
            raise Conflict("Setup is already complete. Sign in instead.")
        user = create_user(session, email=email, name=name, role="admin", password=password)
        session.commit()
    log.info("First admin account created: %s", user.email)
    return user


def bootstrap_admin_from_env(settings: Settings | None = None) -> Optional[User]:
    """Headless deploys: create ``ADMIN_EMAIL`` / ``ADMIN_PASSWORD`` as the first admin when no
    account exists yet. Does nothing once any account exists (change passwords in the app), so
    the blanked ``ADMIN_PASSWORD`` that ``deploy/bootstrap.sh`` leaves behind is harmless.

    Fails closed: with no account yet, half the pair or a pair the account rules reject raises
    ``RuntimeError``, so the server refuses to start instead of serving a first-run setup page
    anyone could claim (``AUTH_REQUIRED``).
    """
    settings = settings or get_settings()
    if not (settings.ADMIN_EMAIL or settings.ADMIN_PASSWORD):
        return None
    with db.new_session() as session:
        if session.scalar(select(User.id).limit(1)) is not None:
            return None
        if not (settings.ADMIN_EMAIL and settings.ADMIN_PASSWORD):
            raise RuntimeError(
                "Set both ADMIN_EMAIL and ADMIN_PASSWORD to create the first admin (or neither, and create it "
                "on the first-run setup page)."
            )
        try:
            user = setup_first_admin(
                session, email=settings.ADMIN_EMAIL, name=settings.ADMIN_NAME or "Administrator",
                password=settings.ADMIN_PASSWORD,
            )
        except ServiceError as exc:
            log.error("ADMIN_EMAIL / ADMIN_PASSWORD rejected: %s", exc.detail)
            raise RuntimeError(f"ADMIN_EMAIL / ADMIN_PASSWORD rejected: {exc.detail}") from exc
        from app.services import history_admin  # noqa: PLC0415 - the history imports the accounts

        history_admin.record_first_admin(session, user, source="env")
        session.commit()
        return user


def _active_admins(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True))) or 0


def update_user(
    session: Session,
    actor: AuthUser,
    user: User,
    *,
    name: Optional[str] = None,
    role: Optional[str] = None,
    active: Optional[bool] = None,
) -> None:
    if name is not None:
        user.name = clean_name(name)
    demoting = role is not None and role != "admin" and user.role == "admin"
    deactivating = active is False and user.active
    if user.id == actor.id and (demoting or deactivating):
        raise Forbidden("You can’t remove your own admin access. Ask another admin.")
    if (demoting or deactivating) and user.role == "admin" and user.active and _active_admins(session) <= 1:
        raise Conflict("This is the only active admin. Make someone else an admin first.")
    if role is not None:
        user.role = check_role(role)
    if active is not None:
        user.active = bool(active)
        if active:
            user.failed_logins = 0
            user.locked_until = None
    if deactivating:
        revoke_user_sessions(session, user.id)


def reset_password(session: Session, user: User, password: Optional[str] = None) -> str:
    """Admin reset: sets ``password`` (or a generated temporary one), asks for a new one at the
    next sign-in, unlocks the account and signs it out everywhere. Returns the new password."""
    new = password or passwords.temporary_password()
    check_password(new, email=user.email, name=user.name)
    user.password_hash = passwords.hash_password(new)
    user.password_changed_at = now_utc()
    user.must_change_password = True
    user.password_change_reason = "temporary"
    user.failed_logins = 0
    user.locked_until = None
    revoke_user_sessions(session, user.id)
    return new


class WrongPassword(InvalidInput):
    pass


def change_own_password(session: Session, user: User, current: str, new: str, keep_session_id: Optional[str]) -> None:
    if not passwords.verify_password(user.password_hash, current or ""):
        raise WrongPassword("Your current password is incorrect.")
    if current == new:
        raise InvalidInput("Choose a password different from the current one.")
    check_password(new, email=user.email, name=user.name)
    user.password_hash = passwords.hash_password(new)
    user.password_changed_at = now_utc()
    user.must_change_password = False
    user.password_change_reason = None
    revoke_user_sessions(session, user.id, except_id=keep_session_id)


# ----------------------------------------------------------------------- sign-in

def _minutes(seconds: float) -> str:
    m = max(1, int(round(seconds / 60)))
    return "1 minute" if m == 1 else f"{m} minutes"


def too_many_attempts(seconds: float) -> TooManyAttempts:
    return TooManyAttempts(f"Too many failed sign-ins. Try again in {_minutes(seconds)}.", seconds)


INVALID_CREDENTIALS = "Email or password is incorrect."


def authenticate(session: Session, email: str, password: str, client_ip: str) -> User:
    """Check a sign-in. Raises ``BadCredentials`` (401) or ``TooManyAttempts`` (429)."""
    settings = get_settings()
    wait = ip_failures.blocked_for(client_ip)
    if wait:
        raise too_many_attempts(wait)
    key = (email or "").strip().lower()[:254]
    user = find_user(session, key) if key else None
    now = now_utc()

    if user is None:
        passwords.verify_password(None, password or "")  # same cost as a real check
        ip_failures.add(client_ip)
        wait = unknown_email_failures.blocked_for(key)
        if wait:
            raise too_many_attempts(wait)
        if unknown_email_failures.add(key) >= settings.LOGIN_MAX_FAILURES:
            raise too_many_attempts(settings.LOGIN_LOCKOUT_MINUTES * 60)
        raise BadCredentials(INVALID_CREDENTIALS)

    if user.locked_until is not None and user.locked_until > now:
        passwords.verify_password(None, password or "")
        raise too_many_attempts((user.locked_until - now).total_seconds())

    ok = passwords.verify_password(user.password_hash, password or "")
    if not ok or not user.active:
        ip_failures.add(client_ip)
        if ok:  # right password for a deactivated account: don't count it toward a lockout
            raise BadCredentials(INVALID_CREDENTIALS, account=user, deactivated=True)
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= settings.LOGIN_MAX_FAILURES:
            user.failed_logins = 0
            user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
            session.commit()
            log.warning("Account locked after repeated failed sign-ins: %s", user.email)
            locked = too_many_attempts(settings.LOGIN_LOCKOUT_MINUTES * 60)
            locked.locked_account = user
            raise locked
        session.commit()
        raise BadCredentials(INVALID_CREDENTIALS, account=user)

    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    if not user.must_change_password:
        # Only now is the password known: one set before the rules got stricter (shorter than
        # PASSWORD_MIN_LENGTH, or since found on the common list) must be replaced to go on.
        problem = password_problem(password or "", email=user.email, name=user.name)
        if problem:
            user.must_change_password = True
            user.password_change_reason = "policy"
            log.info("Password of %s no longer meets the password rules: asked to choose a new one", user.email)
    return user


# ----------------------------------------------------------------------- sessions

def create_session(session: Session, user: User, *, ip: Optional[str], user_agent: Optional[str]) -> str:
    """Start a session for ``user``; returns the cookie token (stored only as its hash)."""
    now = now_utc()
    session.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    token = secrets.token_urlsafe(32)
    session.add(
        AuthSession(
            id=token_id(token),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(days=get_settings().session_days),
            ip=(ip or "")[:64] or None,
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    return token


@dataclass(frozen=True)
class ResolvedSession:
    user: AuthUser
    session_id: str
    #: True when the expiry moved forward: the cookie should be re-sent with a fresh Max-Age.
    refreshed: bool
    #: Seconds until the session ends (the cookie's Max-Age when it is re-sent).
    max_age_s: int = 0


def session_deadline(row: AuthSession, now: datetime) -> datetime:
    """When ``row`` ends if used now: ``SESSION_DAYS`` from now (sliding), but never later than
    ``SESSION_MAX_DAYS`` after it started (absolute)."""
    settings = get_settings()
    deadline = now + timedelta(days=settings.SESSION_DAYS)
    if settings.SESSION_MAX_DAYS:
        deadline = min(deadline, row.created_at + timedelta(days=settings.SESSION_MAX_DAYS))
    return deadline


def resolve_session(token: str) -> Optional[ResolvedSession]:
    """The active user behind a session cookie, sliding its expiry forward (up to the absolute
    limit); None when the token is unknown, expired, past ``SESSION_MAX_DAYS``, or its account
    is deactivated."""
    if not token or len(token) > 200:
        return None
    sid = token_id(token)
    now = now_utc()
    with db.new_session() as session:
        row = session.get(AuthSession, sid)
        if row is None:
            return None
        deadline = session_deadline(row, now)
        if row.expires_at <= now or deadline <= now:
            session.delete(row)
            session.commit()
            return None
        user = session.get(User, row.user_id)
        if user is None or not user.active:
            session.delete(row)
            session.commit()
            return None
        refreshed = now - row.last_seen_at >= SESSION_TOUCH_INTERVAL
        if refreshed:
            row.last_seen_at = now
            row.expires_at = deadline
            session.commit()
        remaining = int((min(row.expires_at, deadline) - now).total_seconds())
        return ResolvedSession(auth_user(user), sid, refreshed, max(0, remaining))


def revoke_session(session: Session, session_id: str) -> None:
    session.execute(delete(AuthSession).where(AuthSession.id == session_id))


def revoke_user_sessions(session: Session, user_id: str, except_id: Optional[str] = None) -> None:
    stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
    if except_id:
        stmt = stmt.where(AuthSession.id != except_id)
    session.execute(stmt)
