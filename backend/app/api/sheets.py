"""Sheets: listing, detail, metadata edits, images, scale and re-analysis."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import or_, select

from app import jobs, storage
from app.api.deps import DB, get_or_404
from app.models import Document, Job, Project, Sheet
from app.pipeline import orchestrator
from app.schemas import JobOut, ReanalyzeRequest, ScaleRestore, ScaleSet, SheetDetail, SheetOut, SheetUpdate
from app.services import audit, persistence, history_events, sheet_region, validation
from app.services.errors import Conflict, NotFound
from app.services.scales import apply_scale, restore_scale
from app.services.serializers import job_out, sheet_counts, sheet_detail, sheet_out, sheets_out

router = APIRouter(tags=["sheets"])

IMAGE_CACHE_CONTROL = "private, max-age=86400"


def _sheet_out(session, sheet: Sheet) -> SheetOut:
    return sheet_out(sheet, sheet_counts(session, [sheet.id])[sheet.id])


@router.get("/projects/{project_id}/sheets", response_model=list[SheetOut])
def list_sheets(project_id: str, session: DB) -> list[SheetOut]:
    get_or_404(session, Project, project_id)
    sheets = list(
        session.scalars(
            select(Sheet)
            .join(Document, Sheet.document_id == Document.id)
            .where(Sheet.project_id == project_id)
            .order_by(Document.created_at, Document.id, Sheet.page_index)
        )
    )
    return sheets_out(session, sheets)


@router.get("/sheets/{sheet_id}", response_model=SheetDetail)
def get_sheet(sheet_id: str, session: DB) -> SheetDetail:
    return sheet_detail(session, get_or_404(session, Sheet, sheet_id))


@router.patch("/sheets/{sheet_id}", response_model=SheetOut)
def update_sheet(sheet_id: str, body: SheetUpdate, session: DB) -> SheetOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    data = body.model_dump(exclude_unset=True)
    edited: list[str] = []
    before = history_events.sheet_state(sheet)
    if "sheet_number" in data:
        sheet.sheet_number = validation.clean_text(data["sheet_number"] or "").strip()[:50] or None
        edited.append("sheet_number")
    if "title" in data:
        sheet.title = validation.clean_text(data["title"] or "").strip()[:300] or None
        edited.append("title")
    if data.get("discipline") is not None:
        sheet.discipline = validation.discipline(data["discipline"])
        edited.append("discipline")
    if data.get("sheet_type") is not None:
        sheet.sheet_type = validation.sheet_type(data["sheet_type"])
        edited.append("sheet_type")
    if data.get("included") is not None:
        sheet.included = bool(data["included"])
        edited.append("included")
    if data.get("reviewed") is not None:
        sheet.reviewed = bool(data["reviewed"])
    if edited:
        persistence.mark_user_fields(sheet, edited)
    history_events.record_sheet_update(session, sheet, before)
    session.commit()
    return _sheet_out(session, sheet)


# ------------------------------------------------------------------------- images

def _image_response(request: Request, sheet: Sheet, relative: str) -> Response:
    doc_dir = storage.document_dir(sheet.project_id, sheet.document_id)
    try:
        path: Path = storage.resolve_inside(doc_dir, relative)
    except storage.UnsafePathError as exc:
        raise NotFound("Image not found") from exc
    if not path.is_file():
        raise NotFound("Image not available")
    st = path.stat()
    etag = f'"{sheet.id[:12]}-{st.st_mtime_ns:x}-{st.st_size:x}"'
    headers = {"ETag": etag, "Cache-Control": IMAGE_CACHE_CONTROL}
    inm = request.headers.get("if-none-match")
    if inm and etag in [t.strip() for t in inm.split(",")]:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return FileResponse(path, media_type="image/png", headers=headers)


@router.get("/sheets/{sheet_id}/image")
def sheet_image(sheet_id: str, request: Request, session: DB) -> Response:
    sheet = get_or_404(session, Sheet, sheet_id)
    return _image_response(request, sheet, sheet.image_path)


@router.get("/sheets/{sheet_id}/image/region")
def sheet_image_region(sheet_id: str, session: DB, x: float, y: float, w: float, h: float, dpi: int) -> Response:
    """A sharp close-up of part of the sheet (sheet points, at ``dpi``), for zoom levels past the
    sheet image's own resolution (:mod:`app.services.sheet_region`). The image covers the
    rectangle clipped to the sheet and widened to whole pixels (``floor(x * dpi / 72)`` ..
    ``ceil((x + w) * dpi / 72)``)."""
    sheet = get_or_404(session, Sheet, sheet_id)
    png = sheet_region.region_png(sheet, x, y, w, h, dpi)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": IMAGE_CACHE_CONTROL})


@router.get("/sheets/{sheet_id}/thumb")
def sheet_thumb(sheet_id: str, request: Request, session: DB) -> Response:
    sheet = get_or_404(session, Sheet, sheet_id)
    return _image_response(request, sheet, sheet.thumb_path or sheet.image_path)


# -------------------------------------------------------------------------- scale

@router.post("/sheets/{sheet_id}/scale", response_model=SheetOut)
def set_scale(sheet_id: str, body: ScaleSet, session: DB) -> SheetOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    apply_scale(session, sheet, body)
    session.commit()
    return _sheet_out(session, sheet)


@router.post("/sheets/{sheet_id}/scale/restore", response_model=SheetOut)
def restore_sheet_scale(sheet_id: str, body: ScaleRestore, session: DB) -> SheetOut:
    """Undo a scale change: put back the scale state an earlier response showed."""
    sheet = get_or_404(session, Sheet, sheet_id)
    restore_scale(session, sheet, body)
    session.commit()
    return _sheet_out(session, sheet)


# --------------------------------------------------------------------- reanalyze

def _start_reanalysis(sheet_id: str, overrides: dict, keep_reviewed: bool, actor=None):
    def run(progress) -> None:
        before = history_events.item_counts(sheet_id)
        try:
            orchestrator.reanalyze_sheet(sheet_id, overrides, keep_reviewed, progress)
        except BaseException as exc:
            history_events.record_reanalysis(sheet_id, before, overrides, keep_reviewed, actor, failed=exc)
            raise
        history_events.record_reanalysis(sheet_id, before, overrides, keep_reviewed, actor)

    return run


@router.post("/sheets/{sheet_id}/reanalyze", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def reanalyze(sheet_id: str, body: ReanalyzeRequest, session: DB) -> JobOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    # Validate now (readable 422); the job merges them into the sheet's stored overrides.
    # Values: system code = treat style as that pipe system, None = not a pipe, "" = clear.
    overrides = validation.validate_style_overrides(body.style_overrides)
    busy = session.scalar(
        select(Job.id)
        .where(
            Job.status.in_(jobs.ACTIVE_STATUSES),
            or_(Job.sheet_id == sheet.id, (Job.document_id == sheet.document_id) & (Job.kind == "analyze_document")),
        )
        .limit(1)
    )
    if busy:
        raise Conflict("This sheet is already being analyzed. Wait for it to finish.")
    job = jobs.create_job(
        session,
        "reanalyze_sheet",
        sheet.project_id,
        document_id=sheet.document_id,
        sheet_id=sheet.id,
        params={"style_overrides": overrides, "keep_reviewed": body.keep_reviewed},
        message="Waiting to re-analyze",
    )
    session.commit()
    jobs.submit(job.id, _start_reanalysis(sheet.id, overrides, body.keep_reviewed, audit.current_actor(session)))
    return job_out(job)
