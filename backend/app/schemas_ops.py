"""Schemas for background count-by-example jobs and the operational health check."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas import FindSimilarResult, JobOut


class FindSimilarJobOut(BaseModel):
    """A count-by-example job and, once it is done, what it found."""

    job: JobOut
    result: Optional[FindSimilarResult] = None


CheckStatus = Literal["ok", "warn", "fail"]


class HealthCheck(BaseModel):
    status: CheckStatus
    detail: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)


class HealthReport(BaseModel):
    """``GET /api/health?deep=1``: overall status plus each check. ``fail`` answers 503."""

    status: CheckStatus
    version: str
    llm_available: bool
    uptime_s: float
    checks: dict[str, HealthCheck]
    #: Plain-language problems an operator should act on (empty when all is well).
    alerts: list[str] = Field(default_factory=list)
