"""Health check and shared vocabularies."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import systems
from app.config import APP_VERSION, get_settings
from app.pipeline import llm

log = logging.getLogger(__name__)
router = APIRouter(tags=["meta"])


def llm_available() -> bool:
    """True when the vision-LLM helpers are configured (API key present, not disabled)."""
    try:
        return bool(llm.is_available())
    except Exception:
        log.debug("LLM helpers unavailable", exc_info=True)
        return False


def llm_reason() -> str | None:
    """Why the assists are off (``no_key`` / ``disabled_by_server`` / ``key_rejected``), else None.

    Bookkeeping only (configuration and a remembered 401/403): never calls the API.
    """
    try:
        return llm.unavailable_reason()
    except Exception:
        log.debug("LLM reason unavailable", exc_info=True)
        return "disabled_by_server"


@router.api_route("/health", methods=["GET", "HEAD"], response_model=None)
def health(request: Request, deep: bool = False) -> Any:
    """Liveness (``status: ok``); ``?deep=1`` runs every operational check (503 on a failure).
    ``HEAD`` answers the same status code, for uptime monitors and load balancers that use it.

    The deep report's details (sentences, numbers) go to admins, loopback callers and anyone
    sending ``X-Health-Token`` (``HEALTH_TOKEN``); others get the statuses only.
    """
    if not deep:
        return {"status": "ok", "llm_available": llm_available(), "version": APP_VERSION}
    from app.services import health as health_service

    result = health_service.report(details=_health_details_allowed(request))
    return JSONResponse(result.model_dump(mode="json"), status_code=503 if result.status == "fail" else 200)


def _health_details_allowed(request: Request) -> bool:
    import hmac

    from app.observability import ops_settings

    token = ops_settings().HEALTH_TOKEN
    given = request.headers.get("x-health-token") or ""
    if token and given and hmac.compare_digest(token.encode(), given.encode()):
        return True
    user = getattr(request.state, "user", None)
    if getattr(user, "role", None) == "admin":
        return True
    client = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for")
    return not forwarded and client in ("127.0.0.1", "::1", "localhost", "testclient")


@router.get("/meta")
def meta() -> dict[str, Any]:
    available = llm_available()
    settings = get_settings()
    return {
        **systems.meta_payload(),
        "llm_available": available,
        # null when available; otherwise why not, so the UI can say what to do about it.
        "llm_reason": None if available else (llm_reason() or "disabled_by_server"),
        "max_upload_mb": settings.MAX_UPLOAD_MB,
        "max_pages": settings.MAX_PAGES,
    }
