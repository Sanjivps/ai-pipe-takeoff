"""Count-by-example as a background job (project-wide searches take a while on big sets).

``POST /api/sheets/{id}/fixtures/find-similar`` (in :mod:`app.api.items`) still answers
synchronously; the web app uses the job for project scope and polls it.
"""
from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import DB, get_or_404
from app.models import Job, Sheet
from app.schemas import FindSimilarRequest, JobOut
from app.schemas_ops import FindSimilarJobOut
from app.services import find_similar as service
from app.services.errors import NotFound
from app.services.serializers import job_out

router = APIRouter(tags=["items"])


@router.post(
    "/sheets/{sheet_id}/fixtures/find-similar/jobs",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_find_similar_job(sheet_id: str, body: FindSimilarRequest, session: DB) -> JobOut:
    """Queue a count-by-example; poll ``GET /api/jobs/{id}/find-similar`` for progress and result."""
    sheet = get_or_404(session, Sheet, sheet_id)
    return job_out(service.start_job(session, sheet, body))


@router.get("/jobs/{job_id}/find-similar", response_model=FindSimilarJobOut, tags=["jobs"])
def get_find_similar_job(job_id: str, session: DB) -> FindSimilarJobOut:
    job = get_or_404(session, Job, job_id)
    if job.kind != service.JOB_KIND:
        raise NotFound("Job not found")
    return FindSimilarJobOut(job=job_out(job), result=service.job_result(job))
