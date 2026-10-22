"""Client Excel template of a project (upload, describe, map, remove).

The filled template itself is ``GET /projects/{pid}/export.xlsx?template=1`` (api/takeoff.py).
"""
from __future__ import annotations

from fastapi import APIRouter, File, Response, UploadFile, status

from app.api.deps import DB, get_or_404
from app.models import Project
from app.schemas_exports import ExportTemplateCopy, ExportTemplateInfo, ExportTemplateSource, ExportTemplateUpdate
from app.services import exports

router = APIRouter(tags=["exports"])


@router.post(
    "/projects/{project_id}/export-template", response_model=ExportTemplateInfo, status_code=status.HTTP_201_CREATED
)
def upload_export_template(project_id: str, session: DB, file: UploadFile = File(...)) -> ExportTemplateInfo:
    project = get_or_404(session, Project, project_id)
    info = exports.upload_template(session, project, file)
    session.commit()
    return info


@router.get("/projects/{project_id}/export-template/sources", response_model=list[ExportTemplateSource])
def export_template_sources(project_id: str, session: DB) -> list[ExportTemplateSource]:
    """Other projects' Excel templates this project can reuse."""
    return exports.template_sources(session, get_or_404(session, Project, project_id))


@router.post(
    "/projects/{project_id}/export-template/copy", response_model=ExportTemplateInfo,
    status_code=status.HTTP_201_CREATED,
)
def copy_export_template(project_id: str, body: ExportTemplateCopy, session: DB) -> ExportTemplateInfo:
    """Use another project's Excel template and its column mapping (replaces any template here)."""
    project = get_or_404(session, Project, project_id)
    source = get_or_404(session, Project, body.source_project_id)
    info = exports.copy_template(session, project, source)
    session.commit()
    return info


@router.get("/projects/{project_id}/export-template", response_model=ExportTemplateInfo)
def describe_export_template(project_id: str, session: DB) -> ExportTemplateInfo:
    return exports.describe_template(session, get_or_404(session, Project, project_id))


@router.put("/projects/{project_id}/export-template", response_model=ExportTemplateInfo)
def update_export_template(project_id: str, body: ExportTemplateUpdate, session: DB) -> ExportTemplateInfo:
    project = get_or_404(session, Project, project_id)
    info = exports.update_template(session, project, body)
    session.commit()
    return info


@router.delete("/projects/{project_id}/export-template", status_code=status.HTTP_204_NO_CONTENT)
def delete_export_template(project_id: str, session: DB) -> Response:
    project = get_or_404(session, Project, project_id)
    exports.delete_template(session, project)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
