"""Document upload / listing / deletion and background-job status."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, File, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from app import jobs, sandbox, storage, timefmt
from app.api.deps import DB, get_or_404
from app.auth import quotas
from app.config import get_settings
from app.models import Document, Job, Project, new_id
from app.pipeline import orchestrator, upload_check
from app.schemas import DocumentOut, JobOut, UploadResult
from app.services import cad_intake, history_events
from app.services.errors import Conflict, InvalidInput, NotFound, ServiceError, too_large_message
from app.services.serializers import document_out, job_out

log = logging.getLogger(__name__)
router = APIRouter(tags=["documents"])

_CHUNK = 1024 * 1024
_MAGIC_WINDOW = 1024  # the PDF spec tolerates junk before the header


class PayloadTooLarge(ServiceError):
    status_code = 413


class UnsupportedMedia(ServiceError):
    status_code = 415


def _receive(upload: UploadFile, dest: Path, max_bytes: int) -> tuple[int, str, str]:
    """Stream the upload to ``dest`` enforcing the size limit and the file type (PDF, DXF, DWG).

    Returns (size in bytes, SHA-256 hex digest, source format "pdf" | "dxf" | "dwg").
    """
    size = 0
    head = b""
    digest = hashlib.sha256()
    with dest.open("wb") as out:
        while chunk := upload.file.read(_CHUNK):
            if len(head) < _MAGIC_WINDOW:
                head += chunk[: _MAGIC_WINDOW - len(head)]
                if len(head) >= _MAGIC_WINDOW:
                    cad_intake.check_head(head, upload.filename)  # 415 early for unsupported files
            size += len(chunk)
            if size > max_bytes:
                raise PayloadTooLarge(too_large_message(max_bytes))
            out.write(chunk)
            digest.update(chunk)
    if size == 0:
        raise InvalidInput("This file is empty. Check that it opens on your computer, then upload it again.")
    return size, digest.hexdigest(), cad_intake.source_format(head, upload.filename)


def _refuse_duplicate(session, project_id: str, sha256: str) -> None:
    same = session.scalar(
        select(Document).where(Document.project_id == project_id, Document.sha256 == sha256).limit(1)
    )
    if same is not None:
        when = timefmt.long_day_text(same.created_at)
        raise Conflict(
            f"This file is already in the project as {same.filename} (uploaded {when}). "
            "Uploading it again would count every sheet twice."
        )


def _has_copy(session, doc: Document) -> bool:
    return session.scalar(
        select(Document.id)
        .where(Document.project_id == doc.project_id, Document.sha256 == doc.sha256, Document.id != doc.id)
        .limit(1)
    ) is not None


UNREADABLE_PDF = ("Couldn’t read this PDF. It may be damaged. Check that it opens in a PDF viewer, "
                  "then upload it again.")


def _inspect_pdf(path: Path, max_pages: int) -> int:
    """Open the PDF once to reject encrypted / unreadable / oversized files early.

    Returns the page count. Only the page tree is read (no page content), so this stays
    cheap even for a file at the upload size limit. The file is opened in a short-lived
    child process with a time and memory limit (``app.sandbox``): a file that crashes or
    hangs the PDF reader is refused, and the server is not affected.
    """
    settings = get_settings()
    try:
        status, pages = sandbox.run_isolated(
            upload_check.inspect_pdf, str(path), timeout=float(settings.UPLOAD_CHECK_TIMEOUT_S),
            limits=sandbox.Limits(memory_mb=int(settings.UPLOAD_CHECK_MEMORY_MB),
                                  address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)), name="upload-check")
    except sandbox.SandboxError as exc:
        log.warning("Upload check failed: %s (%s)", exc.reason, exc.detail)
        raise InvalidInput(f"Couldn’t read this PDF ({exc.reason}). It may be damaged. Check that it opens in a "
                           "PDF viewer, or print it to a new PDF, and upload that copy.") from exc
    if status == "password":
        raise InvalidInput("This PDF is password-protected. Remove the password, or print it to a new PDF, "
                           "and upload that copy.")
    if status != "ok":
        raise InvalidInput(UNREADABLE_PDF)
    if pages < 1:
        raise InvalidInput("This PDF has no sheets. Check that it opens in a PDF viewer, then upload it again.")
    if pages > max_pages:
        raise PayloadTooLarge(
            f"This PDF has {pages:,} sheets, more than the {max_pages:,} allowed in one upload. "
            "Split the set into smaller PDFs and upload them separately."
        )
    return int(pages)


def _start_analysis(document_id: str):
    def run(progress) -> None:
        try:
            orchestrator.analyze_document(document_id, progress)
        except BaseException as exc:
            history_events.record_document_analysis(document_id, failed=exc)
            raise
        history_events.record_document_analysis(document_id)

    return run


@router.post("/projects/{project_id}/documents", response_model=UploadResult, status_code=status.HTTP_201_CREATED)
def upload_document(
    project_id: str, session: DB, request: Request, file: UploadFile = File(...), allow_duplicate: bool = False
) -> UploadResult:
    project = get_or_404(session, Project, project_id)
    settings = get_settings()
    user = getattr(request.state, "user", None)
    uploader = user.id if user is not None else None
    quotas.check_upload(session, uploader)  # before receiving anything
    document_id = new_id()
    doc_dir = storage.ensure_document_dir(project.id, document_id)
    try:
        part = doc_dir / "upload.part"
        size, sha256, source_format = _receive(file, part, settings.max_upload_bytes)
        quotas.check_upload(session, uploader, size)
        if not allow_duplicate:
            _refuse_duplicate(session, project.id, sha256)
        if source_format == "pdf":
            page_count = _inspect_pdf(part, settings.MAX_PAGES)
            os.replace(part, storage.source_pdf_path(project.id, document_id))
        else:  # DXF / DWG: kept as source.dxf / source.dwg; the job writes source.pdf
            page_count = cad_intake.accept(part, doc_dir, source_format, settings.MAX_PAGES)

        doc = Document(
            id=document_id,
            project_id=project.id,
            filename=storage.safe_filename(file.filename),
            size_bytes=size,
            page_count=page_count,
            status="queued",
            sha256=sha256,
            source_format=source_format,
        )
        session.add(doc)
        session.flush()
        job = jobs.create_job(
            session, "analyze_document", project.id, document_id=document_id, message="Waiting to start analysis"
        )
        history_events.record_upload(session, doc, duplicate=allow_duplicate and _has_copy(session, doc))
        session.commit()
    except BaseException:
        session.rollback()
        shutil.rmtree(doc_dir, ignore_errors=True)
        raise
    finally:
        file.file.close()

    jobs.submit(job.id, _start_analysis(document_id))
    return UploadResult(document=document_out(doc), job=job_out(job))


@router.post("/documents/{document_id}/reanalyze", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def reanalyze_document(document_id: str, session: DB) -> JobOut:
    """Run the whole analysis again for a file whose analysis failed or was interrupted.

    The document's sheets are rebuilt from the drawing (never re-queued automatically on
    startup: a file that crashes the server would loop and repeat any AI spend).
    """
    doc = get_or_404(session, Document, document_id)
    if doc.status != "error":
        raise Conflict("Only a drawing set whose analysis failed can be analyzed again.")
    busy = session.scalar(
        select(Job.id).where(Job.status.in_(jobs.ACTIVE_STATUSES), Job.document_id == doc.id).limit(1)
    )
    if busy:  # also covers sheet re-analysis jobs, which carry the document id
        raise Conflict("This drawing set is already being analyzed. Wait for it to finish.")
    doc_dir = storage.document_dir(doc.project_id, doc.id)
    if not cad_intake.source_file(doc_dir, doc.source_format).is_file():
        raise NotFound("The uploaded file is missing. Delete it and upload it again.")
    history_events.record_document_retry(session, doc)
    doc.status, doc.error = "queued", None
    job = jobs.create_job(
        session, "analyze_document", doc.project_id, document_id=doc.id, message="Waiting to start analysis"
    )
    session.commit()
    jobs.submit(job.id, _start_analysis(doc.id))
    return job_out(job)


@router.get("/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(project_id: str, session: DB) -> list[DocumentOut]:
    get_or_404(session, Project, project_id)
    docs = session.scalars(
        select(Document).where(Document.project_id == project_id).order_by(Document.created_at, Document.id)
    )
    return [document_out(d) for d in docs]


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: str, session: DB) -> Response:
    doc = get_or_404(session, Document, document_id)
    project_id = doc.project_id
    snapshot = history_events.document_snapshot(session, doc)
    session.delete(doc)
    history_events.record_document_delete(session, project_id, document_id, snapshot)
    session.commit()
    storage.delete_document_dir(project_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/documents/{document_id}/file")
def document_file(document_id: str, session: DB) -> FileResponse:
    doc = get_or_404(session, Document, document_id)
    path = storage.source_pdf_path(doc.project_id, doc.id)
    if not path.is_file():
        raise NotFound("The uploaded file is missing. Delete it and upload it again.")
    return FileResponse(
        path,
        media_type="application/pdf",
        # a CAD upload is served as the PDF of its sheets (written by the analysis)
        filename=doc.filename if doc.source_format in (None, "pdf") else f"{Path(doc.filename).stem}.pdf",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# --------------------------------------------------------------------------- jobs

@router.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
def get_job(job_id: str, session: DB) -> JobOut:
    return job_out(get_or_404(session, Job, job_id))


@router.post("/jobs/{job_id}/cancel", response_model=JobOut, tags=["jobs"])
def cancel_job(job_id: str, session: DB, request: Request) -> JobOut:
    """Stop a queued or running job (an analysis that takes too long, or the wrong file).

    The job ends as failed with "<name> stopped the analysis."; the processes reading its
    file are killed. A stopped document analysis can be run again (``/reanalyze``).
    """
    job = get_or_404(session, Job, job_id)
    if job.status not in jobs.ACTIVE_STATUSES:
        raise Conflict("This analysis has already finished.")
    user = getattr(request.state, "user", None)
    name = (getattr(user, "name", "") or getattr(user, "email", "") or "").strip()
    message = f"{name} stopped the analysis." if name else jobs.CANCELLED_MESSAGE
    if jobs.cancel(job.id, message) == "unknown":  # not running in this server process (left over)
        jobs.fail_job(job.id, message, "Stopped")
    else:
        jobs.wait_job(job.id, timeout=5.0)  # usually ends within a second
    session.expire_all()
    return job_out(get_or_404(session, Job, job_id))


@router.get("/projects/{project_id}/jobs", response_model=list[JobOut], tags=["jobs"])
def list_jobs(project_id: str, session: DB, active: bool = False, limit: int = 50) -> list[JobOut]:
    get_or_404(session, Project, project_id)
    q = select(Job).where(Job.project_id == project_id)
    if active:
        # The active list drives the project page's analysis strip; a count-by-example job
        # is followed by the viewer that started it (GET /jobs/{id}/find-similar).
        q = q.where(Job.status.in_(jobs.ACTIVE_STATUSES), Job.kind != "find_similar")
    q = q.order_by(Job.created_at.desc(), Job.id).limit(max(1, min(limit, 500)))
    return [job_out(j) for j in session.scalars(q)]
