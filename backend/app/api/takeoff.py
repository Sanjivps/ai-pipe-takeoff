"""Project takeoff and exports (CSV / Excel / marked-up PDF)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Response

from app.api.deps import DB, get_or_404
from app.models import Project
from app.schemas import Takeoff
from app.services import approval
from app.services import exports as exports_service
from app.services import takeoff as takeoff_service

router = APIRouter(tags=["takeoff"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _attachment(content: bytes, media_type: str, project: Project, suffix: str, kind: str = "takeoff") -> Response:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    filename = f"{takeoff_service.slug(project.name)}-{kind}-{stamp}.{suffix}"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/projects/{project_id}/takeoff", response_model=Takeoff)
def get_takeoff(
    project_id: str, session: DB, include_existing: Optional[bool] = None, sheet_ids: Optional[str] = None
) -> Takeoff:
    project = get_or_404(session, Project, project_id)
    ids = takeoff_service.parse_sheet_ids(sheet_ids)
    takeoff, _ = takeoff_service.build(session, project, include_existing, ids)
    # The approval covers the default takeoff: reuse this one's fingerprint when it is that one.
    same = approval.is_default_request(include_existing, ids, project)
    takeoff.approval = approval.info(session, project,
                                     current_hash=approval.effective_hash(session, project, takeoff) if same else None,
                                     takeoff=takeoff if same else None)
    return takeoff


@router.get("/projects/{project_id}/export.csv")
def export_csv(
    project_id: str,
    session: DB,
    include_existing: Optional[bool] = None,
    sheet_ids: Optional[str] = None,
    detail: Literal["lines", "items"] = "lines",
    comments: bool = True,
) -> Response:
    """Takeoff lines, or with ``detail=items`` every counted drawing item with its sheet and location.
    ``comments=false`` leaves out the ``# project / status`` lines above the header (for imports)."""
    project = get_or_404(session, Project, project_id)
    ids = takeoff_service.parse_sheet_ids(sheet_ids)
    data = exports_service.export_csv(session, project, include_existing, ids, detail=detail, comments=comments)
    return _attachment(data, "text/csv; charset=utf-8", project, "csv",
                       "takeoff-items" if detail == "items" else "takeoff")


@router.get("/projects/{project_id}/export.xlsx")
def export_xlsx(
    project_id: str,
    session: DB,
    include_existing: Optional[bool] = None,
    sheet_ids: Optional[str] = None,
    template: bool = False,
) -> Response:
    """The formatted workbook, or with ``template=1`` the project's client template filled in."""
    project = get_or_404(session, Project, project_id)
    ids = takeoff_service.parse_sheet_ids(sheet_ids)
    data = exports_service.export_xlsx(session, project, include_existing, ids, template=template)
    return _attachment(data, XLSX, project, "xlsx", "takeoff-template" if template else "takeoff")


@router.get("/projects/{project_id}/export.pdf")
def export_pdf(
    project_id: str, session: DB, include_existing: Optional[bool] = None, sheet_ids: Optional[str] = None
) -> Response:
    project = get_or_404(session, Project, project_id)
    data = takeoff_service.export_pdf(session, project, include_existing, takeoff_service.parse_sheet_ids(sheet_ids))
    # "…-takeoff-markup-YYYYMMDD.pdf": not mixed up with the Excel export's "…-takeoff-…" name.
    return _attachment(data, "application/pdf", project, "pdf", "takeoff-markup")
