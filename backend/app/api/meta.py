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


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "llm_available": llm_available(), "version": APP_VERSION}


@router.get("/meta")
def meta() -> dict[str, Any]:
    return {**systems.meta_payload(), "llm_available": llm_available(), "max_upload_mb": get_settings().MAX_UPLOAD_MB}
