"""Sign-in, sign-out, session status, own password, first-run setup (``/api/auth``)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import DB
from app.auth import SignedInUser, Unauthorized, current_user
from app.auth import service
from app.auth.middleware import SESSION_COOKIE, cookie_secure, session_max_age
from app.auth.schemas import AuthStatus, AuthUserOut, LoginRequest, PasswordChange, SetupRequest
from app.auth.service import AuthUser, BadCredentials, TooManyAttempts
from app.config import get_settings
from app.services import history_admin

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _user_out(user: AuthUser) -> AuthUserOut:
    return AuthUserOut(
        id=user.id, email=user.email, name=user.name, role=user.role, must_change_password=user.must_change_password,
        password_change_reason=user.password_change_reason,  # type: ignore[arg-type]
    )


def _set_session_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=session_max_age(),
        path="/",
        httponly=True,
        samesite="lax",
        secure=cookie_secure(request.scope),
    )


def _clear_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=cookie_secure(request.scope))


def _too_many(exc: TooManyAttempts) -> JSONResponse:
    return JSONResponse({"detail": exc.detail}, status_code=429, headers={"Retry-After": str(exc.retry_after_s)})


@router.get("/status", response_model=AuthStatus)
def auth_status(request: Request) -> AuthStatus:
    """Public. How this install signs in and who (if anyone) is signed in."""
    mode = getattr(request.state, "auth_mode", None) or service.auth_mode()
    user = current_user(request)
    return AuthStatus(
        mode=mode,
        auth_required=service.sign_in_required(mode),
        setup_required=mode != "accounts",
        user=_user_out(user) if user else None,
        password_min_length=get_settings().PASSWORD_MIN_LENGTH,
    )


@router.get("/me", response_model=AuthUserOut)
def me(user: SignedInUser) -> AuthUserOut:
    return _user_out(user)


@router.post("/login", response_model=AuthUserOut, responses={401: {}, 429: {}})
def login(body: LoginRequest, request: Request, response: Response, session: DB):
    if service.auth_mode() != "accounts":
        raise Unauthorized("No accounts exist yet. Create the first admin account instead.")
    ip, agent = _client_ip(request), request.headers.get("user-agent")
    try:
        user = service.authenticate(session, body.email, body.password, ip)
    except TooManyAttempts as exc:
        if exc.locked_account is not None:
            history_admin.record_lockout(session, exc.locked_account, ip=ip, user_agent=agent,
                                         minutes=get_settings().LOGIN_LOCKOUT_MINUTES)
            session.commit()
        return _too_many(exc)
    except BadCredentials as exc:
        if exc.account is not None:
            history_admin.record_sign_in_failed(session, exc.account, ip=ip, user_agent=agent,
                                                deactivated=exc.deactivated)
            session.commit()
        raise
    # A sign-in replaces any session this browser already had.
    old: Optional[str] = getattr(request.state, "auth_session_id", None)
    if old:
        service.revoke_session(session, old)
    token = service.create_session(session, user, ip=ip, user_agent=agent)
    history_admin.record_sign_in(session, user, ip=ip, user_agent=agent)
    session.commit()
    _set_session_cookie(request, response, token)
    return _user_out(service.auth_user(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, session: DB) -> Response:
    sid: Optional[str] = getattr(request.state, "auth_session_id", None)
    if sid:
        service.revoke_session(session, sid)
        user = current_user(request)
        if user is not None:
            history_admin.record_sign_out(session, user)
        session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(request, response)
    return response


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordChange, request: Request, user: SignedInUser, session: DB):
    ip = _client_ip(request)
    wait = service.ip_failures.blocked_for(ip)
    if wait:
        return _too_many(service.too_many_attempts(wait))
    row = service.get_user(session, user.id)
    chosen_after_reset = bool(row.must_change_password)  # the new password asked for at sign-in
    try:
        service.change_own_password(
            session, row, body.current_password, body.new_password,
            keep_session_id=getattr(request.state, "auth_session_id", None),
        )
    except service.WrongPassword:
        service.ip_failures.add(ip)
        raise
    history_admin.record_password_change(session, row, chosen_after_reset=chosen_after_reset)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/setup", response_model=AuthUserOut, status_code=status.HTTP_201_CREATED)
def setup(body: SetupRequest, request: Request, response: Response, session: DB) -> AuthUserOut:
    """First-run setup: create the first admin account and sign it in. 409 once any account exists."""
    user = service.setup_first_admin(session, email=body.email, name=body.name, password=body.password)
    user.last_login_at = service.now_utc()
    ip, agent = _client_ip(request), request.headers.get("user-agent")
    token = service.create_session(session, user, ip=ip, user_agent=agent)
    history_admin.record_first_admin(session, user, source="setup")
    history_admin.record_sign_in(session, user, ip=ip, user_agent=agent)
    session.commit()
    _set_session_cookie(request, response, token)
    return _user_out(service.auth_user(user))
