"""Health check and shared vocabularies."""
from __future__ import annotations

import importlib
import logging
from typing import Any

from fastapi import APIRouter

from app import systems
from app.config import APP_VERSION

log = logging.getLogger(__name__)
router = APIRouter(tags=["meta"])


def llm_available() -> bool:
    """True when the vision-LLM helpers are installed and configured (API key present)."""
    try:
        llm = importlib.import_module("app.pipeline.llm")
        return bool(llm.is_available())
    except Exception:
        log.debug("LLM helpers unavailable", exc_info=True)
        return False


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "llm_available": llm_available(), "version": APP_VERSION}


@router.get("/meta")
def meta() -> dict[str, Any]:
    return {**systems.meta_payload(), "llm_available": llm_available()}
