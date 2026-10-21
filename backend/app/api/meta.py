"""Health check and shared vocabularies."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter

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


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "llm_available": llm_available(), "version": APP_VERSION}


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
