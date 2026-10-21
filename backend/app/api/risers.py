"""Vertical pipe: every riser of a project measured floor to floor."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter

from app.api.deps import DB, get_or_404
from app.models import Project
from app.schemas_risers import RiserReport
from app.services import risers as riser_service

router = APIRouter(tags=["takeoff"])


@router.get("/projects/{project_id}/risers", response_model=RiserReport)
def get_risers(project_id: str, session: DB, include_existing: Optional[bool] = None) -> RiserReport:
    """Floor levels (drawings and settings), each riser's levels, vertical length and basis,
    and what still blocks a riser from being measured (same rules as the takeoff)."""
    project = get_or_404(session, Project, project_id)
    return riser_service.project_report(session, project, include_existing=include_existing)
